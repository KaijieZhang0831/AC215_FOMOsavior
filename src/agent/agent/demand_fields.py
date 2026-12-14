"""Demand signals for the /ask log line: a few keywords, the repos named, the areas the SQL filtered on.

Off by default (enabled(): FOMO_DEMAND_LOG=1 turns it on). With it off nothing below is logged.

The log never holds the question itself. These fields keep only words that say what a question is about,
so `training.demand` can show what users ask about and how that changes over time:

  keywords  up to 8 words of the question, lower-cased, without stop words, numbers or anything that looks
            like an address; none at all when the content filter flags the question
  repos     names written as owner/name, e.g. vllm-project/vllm
  areas     the areas the generated SQL filtered on (area = '...' or area IN (...)), from the answer, not
            from the user's text
  posts     up to 5 Hacker News stories the answer cited: title and link, public data, not the user's text

POST /feedback logs its own line (feedback_fields): the session, helpful or not, and a short comment.

Keywords are singular (tools -> tool, agents -> agent, libraries -> library), so one word is counted once, and
a few two-word terms stay one keyword (world models -> world-model, see PHRASES).

Plain string rules: no model is called.
"""
from __future__ import annotations

import os
import re

from . import content_filter


def enabled() -> bool:
    """Demand logging is off unless FOMO_DEMAND_LOG is 1 (or true/yes/on): with it off, the /ask log line has none
    of the fields below and POST /feedback records nothing. Turned on per deployment, by a team decision."""
    return os.environ.get("FOMO_DEMAND_LOG", "").strip().lower() in ("1", "true", "yes", "on")

MAX_KEYWORDS = 8

_TOKEN = re.compile(r"[a-z][a-z0-9+#.\-]*[a-z0-9+#]|[a-z]{2}")
_REPO = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})\b")
_AREA_EQ = re.compile(r"\barea\s*=\s*'([a-z0-9-]+)'", re.IGNORECASE)
_AREA_IN = re.compile(r"\barea\s+in\s*\(([^)]*)\)", re.IGNORECASE)
_QUOTED = re.compile(r"'([a-z0-9-]+)'")
_ADDRESS = re.compile(r"\S+@\S+|https?://\S+|www\.\S+", re.IGNORECASE)

# English function words, plus words almost every question here has (repo, star, trending ...), which
# would fill every keyword cloud without saying what the question is about.
STOP_WORDS = frozenset("""
a about above after again against all also am an and any are as at be been before being below between both
but by can could did do does doing down during each few for from further had has have having he her here
hers how i if in into is it its itself just me more most my no nor not now of off on once only or other our
out over own same she should so some such than that the their them then there these they this those through
to too under until up very was we were what when where which while who whom why will with would you your
yours show tell give list find get please want know need like compare between vs versus top best biggest
largest fastest new newest latest recent recently today yesterday week weeks month months year years day
days last past ago since many much number rank ranking ranked trend trends trending trendy hot popular
growth grew growing gained gain gaining rising rise star stars starred repo repos repository repositories
project projects github hacker news hn open source open-source library libraries tool tools thing things
one two three four five ten people users user use used using lot lots based via
""".split())


# words that end in s but are not plurals, or whose singular would be wrong
_KEEP_S = frozenset("""news series species kubernetes pandas redis ios macos chaos js ts vs aws gas less css sas
analysis basis axis canvas atlas alias bias status corpus focus plus virus campus genesis nexus bonus
consensus census opus octopus prometheus zeus thus""".split())

MAX_POSTS = 5

# two-word terms kept as one keyword (singular, joined by "-"), so "world models" is not "world" + "model"
PHRASES = ("world model", "video prediction", "tool calling", "function calling", "code review", "code generation",
           "vector database", "computer vision", "reinforcement learning", "knowledge graph", "speech recognition",
           "text to speech", "fine tuning", "small model", "language model", "diffusion model", "browser agent",
           "coding agent", "multi agent", "mcp server", "self hosted", "computer use", "open weight")
_PHRASE = [(re.compile(r"\b" + r"[\s-]+".join(re.escape(w) + "s?" for w in ph.split()) + r"\b"), ph.replace(" ", "-"))
           for ph in PHRASES]


def singular(word: str) -> str:
    """tools -> tool, libraries -> library, boxes -> box; words like news, robotics, analysis stay."""
    if len(word) <= 3 or word in _KEEP_S or word.endswith(("ss", "ics", "sis", "ous")):
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes", "zes")):
        return word[:-2]
    if word.endswith("s"):
        return word[:-1]
    return word


def keywords(question: str, limit: int = MAX_KEYWORDS) -> list[str]:
    """The first `limit` distinct content words of the question, in order."""
    if not question or content_filter.flagged(question):
        return []
    text = _ADDRESS.sub(" ", _REPO.sub(" ", question.lower()))
    for pattern, joined in _PHRASE:
        text = pattern.sub(joined, text)
    out: list[str] = []
    for word in _TOKEN.findall(text):
        word = word.strip(".-")
        if len(word) < 2 or word in STOP_WORDS:
            continue
        word = singular(word)
        if word in STOP_WORDS or word in out:
            continue
        out.append(word)
        if len(out) == limit:
            break
    return out


def repos(question: str) -> list[str]:
    if not question or content_filter.flagged(question):
        return []
    found = []
    for owner, name in _REPO.findall(question):
        repo = f"{owner}/{name.rstrip('.')}".lower()
        if repo not in found and not content_filter.blocked_repo(repo):
            found.append(repo)
    return found


def areas(sql: str) -> list[str]:
    if not sql:
        return []
    found = _AREA_EQ.findall(sql)
    for group in _AREA_IN.findall(sql):
        found += _QUOTED.findall(group)
    return list(dict.fromkeys(a.lower() for a in found))


def posts(sources) -> list[dict]:
    """The Hacker News stories among the cited sources, with a title the content filter lets through."""
    out = []
    for c in sources or []:
        source, title = getattr(c, "source", "") or "", getattr(c, "title", None)
        if not source.startswith("hn") or not title or content_filter.flagged(title):
            continue
        title = title.split(" > ")[0][:200]            # a chunk's title ends in " > section"
        post = {"title": title, "url": getattr(c, "url", None) or ""}
        if title not in [p["title"] for p in out]:
            out.append(post)
        if len(out) == MAX_POSTS:
            break
    return out


def fields(question: str, sql: str, sources=()) -> dict:
    return {"keywords": keywords(question), "repos": repos(question), "areas": areas(sql), "posts": posts(sources)}


MAX_COMMENT = 500
_SPACE = re.compile(r"\s+")


def comment(text: str) -> str:
    """A feedback comment fit for the log: addresses replaced, whitespace collapsed, at most 500 characters,
    and nothing at all but the content filter's notice when it flags the text."""
    text = _SPACE.sub(" ", _ADDRESS.sub("[address]", text or "")).strip()[:MAX_COMMENT]
    return content_filter.WITHHELD if text and content_filter.flagged(text) else text


def feedback_fields(session_id: str, helpful: bool, text: str = "") -> dict:
    """One log entry per POST /feedback. training.demand joins it to the session's last /ask."""
    return {"event": "feedback", "session_id": session_id, "helpful": helpful, "comment": comment(text)}
