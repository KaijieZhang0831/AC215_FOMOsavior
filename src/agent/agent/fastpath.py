"""Fixed queries for two kinds of structured question: answered without retrieval and without the planner call.

  ranking  "Which <area or language> [projects|repos|...] gained the most stars in the past 30 days?"
           "Which projects in <area> gained the most stars in the past 30 days?"  (the Browse areas example)
  count    "How many repositories are tracked in the <area> area?"

The planner writes such queries too, but it reasoned 30-45 s over them (past the model's deadline more than
once), and it counted areas with repos.domain, which holds only the first area of a repo. Here each query is the
website's own definition:

  stars gained in the past 30 days  repo_trends.stars_30d of the latest ranking (status hot or seed): a retained row
                                    keeps the count of the day it was last hot, so it is left out, also when the
                                    same repo is ranked today in another area. One row per repo (a repo can be in
                                    several areas); a NULL count stays NULL and sorts last; ties by name; top 10;
                                    total stars as the Trends page has them (repos.stars_total, else
                                    repo_trends.stars).
  repos tracked in an area          count(DISTINCT repo_name) FROM repo_trends WHERE area = <id> AND status IN
                                    ('hot', 'seed', 'retained'): the count of the Browse areas list
                                    (training/domains.py).

An area is matched by its name on the website, by its id, or by the same words as its name in any order and
number ("AI agent frameworks" is "AI agents and agent frameworks", llm-agents), with a trailing "projects",
"repos", "tools", ... allowed. A language is matched by its exact GitHub name (Python, C++, ...). Names and ids
come from areas.py (config/areas.yaml) and from the database: an area or language the data does not hold is not
matched. Only a question that is one of the templates, word for word, with exactly one area or one language,
takes this path. Anything else goes to the planner as before: another time window or metric, a second area, an
area and a language, a negation or any other condition, a follow-up ("and the next five?").

The SQL runs through sqlguard like the planner's. Its values are an area id or a language taken from the
database, never text from the question. The answer step is unchanged: the model writes the text from the rows;
if that call fails, workflow.run writes the rows out with written_answer() and says so (trace.answer_error).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import duckdb

from . import areas
from .contracts import Table

TOP = 10
MAX_CHARS = 200          # longer questions are not templates
HEAD = "The written answer could not be generated this time, so here is the query result"

_WHICH = r"^(?:which|what) "
_GAINED = (r" (?:have |has )?(?:gained|got|earned|received) the most (?:github )?stars "
           r"(?:in|over|during) the (?:past|last) 30 days$")
_RANKING = [re.compile(_WHICH + r"(?:projects|repos|repositories) in (?P<phrase>.+?)" + _GAINED),
            re.compile(_WHICH + r"(?P<phrase>.+?)" + _GAINED)]
_COUNT = [re.compile(r"^how many (?:repositories|repos|projects) (?:are|is) (?:there )?"
                     r"(?:(?:tracked|listed|followed) )?(?:in|under) (?P<phrase>.+?)$"),
          re.compile(r"^how many (?:repositories|repos|projects) does (?P<phrase>.+?) (?:track|have|contain|list)$")]
# words that add a condition the templates do not have; none of them is in an area name (tests/test_fastpath.py)
_DENY = re.compile(r"\b(?:not|no|non|never|except|excluding|exclude|without|other than|besides|but|vs|versus|"
                   r"compared?|than|only|written in|language|between|since|before|after|per|each|top|"
                   r"next|previous|those|these|them|their|its)\b")   # ("first" would catch "Local-first")
_REPO_NOUNS = ("open source projects", "open-source projects", "projects", "project", "repositories",
               "repository", "repos", "repo")
_AREA_NOUNS = _REPO_NOUNS + ("tools", "libraries", "frameworks", "apps")   # "observability tools" is the area
_STOP = {"and", "the", "a", "an", "of", "for", "in", "on", "to"}


def normalize(question: str) -> str:
    q = question.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    q = re.sub(r"\s+", " ", q).strip().lower()
    return re.sub(r"[\s?.!？。！]+$", "", q)   # also a full-width ? . ! at the end


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("sses"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def words(text: str) -> frozenset[str]:
    """The words of a name or phrase, singular, without "and", "the", ...: equal sets mean the same area."""
    return frozenset(_singular(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-_/]", " ", text.lower())).strip()


def _strip_noun(phrase: str, nouns: tuple[str, ...]) -> str | None:
    for n in nouns:
        if phrase.endswith(" " + n):
            return phrase[: -len(n) - 1].strip()
    return None


@dataclass(frozen=True)
class Route:
    kind: str                 # "area_ranking", "language_ranking" or "area_count"
    sql: str
    target: str               # the area id or the language
    label: str                # what the answer is about, as a reader knows it

    def definition(self, table: Table | None) -> str:
        day = _measured(table)
        to_day = f" to {day}" if day else ""
        if self.kind == "area_count":
            return (f"Repos tracked in the area {self.label} = distinct repos in repo_trends for that area with "
                    f"status hot, seed or retained, the count the website's Browse areas list shows"
                    f"{f' (as of {day})' if day else ''}. hot and seed = in the latest 30-day ranking; retained = hot "
                    f"at some time in the past 12 months. A repo can be tracked in several areas; repos.domain (the "
                    f"first area a repo was filed under) is not used.")
        who = (f"the repos in the latest ranking of the area {self.label}" if self.kind == "area_ranking" else
               f"the repos whose GitHub language is {self.label}, among those in the latest ranking of any area "
               f"(one row per repo; areas lists the ones it is ranked in)")
        return (f"Stars gained in the 30 days{to_day} (repo_trends.stars_30d, from GitHub star history) by {who}: "
                f"status hot or seed; retained repos are left out because their 30-day count is from the day they "
                f"were last hot. Top {TOP}, ties by name; stars_total = latest total stars; burst = most of the 30-day "
                f"stars arrived on one day.")

    def plan(self, table: Table | None) -> dict:
        """What the planner would have replied, for the rest of workflow.run."""
        return {"behavior": "answer", "sql": self.sql, "definition": self.definition(table), "message": "",
                "context_ids": []}

    def written_answer(self, table: Table | None) -> str:
        """The answer when the answer call fails: the rows themselves, said to be the query result."""
        if table is None:
            return f"{HEAD}."
        rows = [dict(zip(table.columns, r)) for r in table.rows]
        day = _measured(table)
        if self.kind == "area_count":
            r = rows[0] if rows else {}
            return (f"{HEAD}: {_n(r.get('repos_tracked'))} repositories are tracked in the area {self.label} "
                    f"({_n(r.get('in_latest_ranking'))} in the latest 30-day ranking, "
                    f"{_n(r.get('retained_from_past_year'))} retained from the past 12 months)"
                    f"{f', as of {day}' if day else ''}.")
        what = f"repos in the area {self.label}" if self.kind == "area_ranking" else f"{self.label} repos"
        if not rows:
            return f"{HEAD}: no {what} are in the latest ranking."
        listed = "; ".join(f"{i}. {r.get('repo_name')} {_gain(r.get('stars_30d'))}"
                           f"{' (most of them on one day)' if r.get('burst') else ''}" for i, r in enumerate(rows, 1))
        return (f"{HEAD}: the {len(rows)} {what} that gained the most stars in the 30 days"
                f"{f' to {day}' if day else ''}: {listed}.")


def _n(v) -> str:
    return "an unknown number of" if v is None else f"{v:,}" if isinstance(v, int) else str(v)


def _gain(v) -> str:
    return "(30-day gain not measured)" if v is None else f"+{v:,}" if isinstance(v, int) else f"+{v}"


def _measured(table: Table | None) -> str:
    """The day of the newest measured_at in the result ("" without one)."""
    if table is None or "measured_at" not in table.columns:
        return ""
    i = table.columns.index("measured_at")
    days = [str(r[i])[:10] for r in table.rows if r[i] is not None]
    return max(days) if days else ""


def _lit(value: str) -> str:
    """A SQL string literal of a value taken from the database (an area id or a language)."""
    return "'" + value.replace("'", "''") + "'"


def ranking_sql(area: str | None = None, language: str | None = None) -> str:
    if (area is None) == (language is None):
        raise ValueError("one of area or language")
    where = f"t.area = {_lit(area)}" if area else f"t.language = {_lit(language)}"
    cols = ["t.repo_name", "max(t.stars_30d) AS stars_30d",
            "coalesce(max(r.stars_total), max(t.stars)) AS stars_total", "bool_or(t.burst) AS burst"]
    cols += ["any_value(t.language) AS language"] if area else ["string_agg(DISTINCT t.area, ', ' ORDER BY t.area) AS areas"]
    cols += ["any_value(t.description) AS description", "max(t.measured_at) AS measured_at"]
    return ("SELECT " + ",\n       ".join(cols) + "\n"
            "FROM repo_trends t\n"
            "LEFT JOIN repos r USING (repo_id)\n"
            f"WHERE t.status IN ('hot', 'seed') AND {where}\n"
            "GROUP BY t.repo_name\n"
            "ORDER BY max(t.stars_30d) DESC NULLS LAST, t.repo_name\n"
            f"LIMIT {TOP}")


def count_sql(area: str) -> str:
    return ("SELECT count(DISTINCT repo_name) AS repos_tracked,\n"
            "       count(DISTINCT repo_name) FILTER (WHERE status IN ('hot', 'seed')) AS in_latest_ranking,\n"
            "       count(DISTINCT repo_name) FILTER (WHERE status = 'retained') AS retained_from_past_year,\n"
            "       max(measured_at) AS measured_at\n"
            "FROM repo_trends\n"
            f"WHERE area = {_lit(area)} AND status IN ('hot', 'seed', 'retained')")


class _Index:
    """The areas and languages of one database, looked up by a phrase of the question."""

    def __init__(self, con: duckdb.DuckDBPyConnection):
        held = {a for (a,) in con.execute("SELECT DISTINCT area FROM repo_trends").fetchall()}
        self.langs = {lang.lower(): lang for (lang,) in con.execute(
            "SELECT DISTINCT language FROM repo_trends WHERE status IN ('hot', 'seed') AND language IS NOT NULL"
        ).fetchall()}
        named = {a.id: a for a in areas.load() if a.id in held}
        self.labels = {a: (f"{named[a].name} ({a})" if a in named else a) for a in held}
        self.exact: dict[str, set[str]] = {}
        self.by_words: dict[frozenset, set[str]] = {}
        for a in held:
            for key in {_plain(a)} | ({_plain(named[a].name)} if a in named else set()):
                self.exact.setdefault(key, set()).add(a)
            if a in named and words(named[a].name):
                self.by_words.setdefault(words(named[a].name), set()).add(a)

    def areas_for(self, phrase: str) -> set[str]:
        p = phrase[4:] if phrase.startswith("the ") else phrase
        p = p[:-5] if p.endswith(" area") else p
        found: set[str] = set()
        for v in filter(None, (p, _strip_noun(p, _AREA_NOUNS))):
            found |= self.exact.get(_plain(v), set()) | self.by_words.get(words(v), set())
        return found

    def languages_for(self, phrase: str) -> set[str]:
        return {self.langs[v] for v in filter(None, (phrase, _strip_noun(phrase, _REPO_NOUNS))) if v in self.langs}


def match(question: str, con: duckdb.DuckDBPyConnection) -> Route | None:
    """The fixed query for the question, or None: the planner answers it."""
    q = normalize(question)
    if not q or len(q) > MAX_CHARS or _DENY.search(q):
        return None
    kind, m = None, None
    for kind, patterns in (("count", _COUNT), ("ranking", _RANKING)):
        m = next(filter(None, (p.match(q) for p in patterns)), None)
        if m:
            break
    if m is None:
        return None
    try:
        index = _Index(con)
    except duckdb.Error:      # no repo_trends in this database
        return None
    phrase = m.group("phrase").strip()
    found_areas = index.areas_for(phrase)
    found_langs = index.languages_for(phrase) if kind == "ranking" else set()
    if len(found_areas) + len(found_langs) != 1:
        return None           # nothing, or more than one thing, by that name: the planner decides
    if found_areas:
        (area,) = found_areas
        if kind == "count":
            return Route("area_count", count_sql(area), area, index.labels[area])
        return Route("area_ranking", ranking_sql(area=area), area, index.labels[area])
    (lang,) = found_langs
    return Route("language_ranking", ranking_sql(language=lang), lang, lang)
