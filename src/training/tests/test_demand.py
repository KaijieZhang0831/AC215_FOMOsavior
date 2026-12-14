"""The demand report reads and writes local files and calls nothing: no model, no cloud."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from training import demand

SAMPLE = Path(__file__).parent / "data" / "demand_log.jsonl"
SCHEMA = Path(__file__).resolve().parents[3] / "src" / "corpus" / "corpus" / "metrics_schema.sql"
T0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def ask(behavior="answer", day=None, **fields):
    e = {"event": "ask", "behavior": behavior, **fields}
    e["_time"] = None if day is None else T0 + timedelta(days=day)
    return e


def write_log(tmp_path, lines):
    path = tmp_path / "log.jsonl"
    path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    return path


# ---------- reading ----------

def test_read_entries_unwraps_cloud_logging_and_keeps_the_time():
    entries = demand.read_entries(SAMPLE)
    assert [e["behavior"] for e in entries] == ["answer", "refuse", "partial"]   # startup, bad line, blank dropped
    assert entries[0]["areas"] == ["llm-agents"]                                   # came from jsonPayload
    assert entries[0]["_time"] == datetime(2026, 12, 10, 9, 0, 0, 123456, tzinfo=timezone.utc)   # nanoseconds cut
    assert entries[1]["_time"].day == 12 and entries[2]["_time"] is None


def test_parse_time_handles_bad_and_naive_values():
    assert demand.parse_time("nonsense") is None and demand.parse_time(None) is None
    assert demand.parse_time("2026-12-01T00:00:00").tzinfo == timezone.utc


# ---------- counting ----------

def test_behavior_shares_add_up_and_unknown_values_are_other():
    s = demand.summarize([ask(), ask("refuse"), ask("partial"), ask("weird"), {"event": "ask"}])
    assert s["total"] == 5
    assert s["behaviors"] == {"answer": 1, "partial": 1, "refuse": 1, "other": 2}
    assert sum(s["shares"].values()) == pytest.approx(1.0)


def test_entries_without_areas_count_under_none():
    s = demand.summarize(demand.read_entries(SAMPLE), min_count=1)
    assert s["areas"][demand.NONE] == {"asked": 1, "refused": 0, "partial": 1, "gap_rate": 1.0}
    assert s["top_repos"] == [("langchain-ai/langgraph", 1)] and s["top_keywords"] == [("agent", 1)]   # made singular
    assert s["first"].startswith("2026-12-10") and s["last"].startswith("2026-12-12")


def test_gaps_rank_by_rate_and_skip_small_areas():
    entries = ([ask("refuse", areas=["world-models"])] * 3 + [ask(areas=["world-models"])] * 2
               + [ask(areas=["llm-agents"])] * 10
               + [ask("refuse", areas=["robotics"])] * 2)          # 100% refused, but only 2 questions
    s = demand.summarize(entries, min_count=5)
    assert [g["area"] for g in s["gaps"]] == ["world-models", "llm-agents"]
    assert s["gaps"][0]["gap_rate"] == pytest.approx(0.6)
    assert s["areas"]["robotics"]["asked"] == 2                   # still listed, just not ranked


def test_terms_count_once_per_question():
    s = demand.summarize([ask(areas=["a", "b"], repos=["x/y", "x/y"]), ask(areas="a", repos="x/y")])
    assert s["areas"]["a"]["asked"] == 2 and s["areas"]["b"]["asked"] == 1
    assert s["top_repos"] == [("x/y", 2)]


def test_llm_calls_mean_skips_missing_and_bad_values():
    s = demand.summarize([ask(llm_calls=2), ask(llm_calls=4), ask(), ask(llm_calls="3"), ask(llm_calls=True)])
    assert s["llm_calls"] == {"total": 6, "mean": 3.0, "entries": 2}
    assert demand.summarize([ask()])["llm_calls"]["mean"] is None


# ---------- time ----------

def test_between_keeps_the_window_and_drops_untimed_entries():
    entries = [ask(day=0), ask(day=5), ask(day=9), ask()]
    assert len(demand.between(entries, None, None)) == 4
    assert [e["_time"].day for e in demand.between(entries, T0 + timedelta(days=2), T0 + timedelta(days=9))] == [6, 10]


def test_trend_finds_rising_terms_and_ignores_small_ones():
    before = [ask(day=d, keywords=["mcp"]) for d in range(0, 7)] + [ask(day=3, keywords=["genie"])]
    now = ([ask(day=d, keywords=["mcp", "genie"]) for d in range(7, 14)]
           + [ask(day=8, keywords=["mcp", "tiny"])] * 2 + [ask(day=9, keywords=["fresh"])] * 3)
    t = demand.trend(before + now, days=7, min_count=3)
    rows = {r["term"]: r for r in t["rising"]["keywords"]}
    assert [r["term"] for r in t["rising"]["keywords"]] == ["genie", "fresh", "mcp"]   # +6, +3 (new), +2
    assert rows["genie"]["before"] == 1 and rows["genie"]["now"] == 7 and not rows["genie"]["new"]
    assert rows["fresh"]["new"] and "tiny" not in rows                                 # 2 < min_count
    assert t["current"] == 12 and t["previous"] == 8


def test_trend_without_times_is_empty():
    t = demand.trend([ask(keywords=["x"])])
    assert t["now"] is None and t["rising"] == {"keywords": [], "repos": [], "areas": []}


# ---------- output ----------

def test_report_mentions_trend_gaps_and_that_a_person_decides():
    entries = [ask("refuse", day=10, areas=["world-models"], keywords=["genie"], llm_calls=1)] * 5
    s = demand.summarize(entries)
    text = demand.report(s, demand.trend(entries), "last 7 days")
    assert "world-models: 100% of 5" in text and "genie 0->5 (new)" in text and "a person decides" in text
    assert "none yet" in demand.report(demand.summarize([ask()]))
    assert "nothing rising" in demand.report(s, demand.trend([ask(day=0, keywords=["x"])]))


def test_normalise_makes_keywords_singular():
    assert demand.normalise({"keywords": ["Agents", "agent", "tools", 3]})["keywords"] == ["agent", "tool"]


def test_summary_counts_posts_once_per_question():
    entries = [ask(posts=[{"title": "Show HN: X", "url": "u"}, {"title": "Show HN: X"}]),
               ask(posts=["Show HN: X", 3, {"url": "no title"}]), ask(posts="not a list")]
    s = demand.summarize(entries)
    assert s["top_posts"] == [("Show HN: X", 2)] and "posts cited, most first" in demand.report(s)


def test_page_data_keeps_derived_fields_only_and_a_week_before_the_chart():
    entries = [ask(day=d, keywords=["mcp"], posts=[{"title": "P", "url": "https://x"}], behavior="refuse",
                   session_id="s1") for d in range(0, 40, 3)]
    data = demand.page_data(entries, days=30)
    assert data["end"] == int((T0 + timedelta(days=39)).timestamp()) and data["posts"] == [["P", "https://x"]]
    first = min(r[0] for r in data["rows"])
    assert first > data["end"] - 38 * 86400 and len(data["rows"]) == 13           # 37 days kept: 30 + 7
    assert data["rows"][0][1:] == [["mcp"], [], [0]] and data["leaders"] is None and not data["sample"]
    assert "refuse" not in json.dumps(data) and "s1" not in json.dumps(data)
    assert demand.page_data([ask()])["rows"] == []
    assert demand.page_data([ask(day=1, sample=True)])["sample"]


def test_page_embeds_the_data_safely_and_loads_nothing():
    out = demand.page(demand.page_data([ask(day=0, keywords=["</script><b>x"])]))
    assert "</script><b>" not in out.split("const D =")[1].split(";\n")[0]
    assert "<h1>Question trends</h1>" in out and 'href="/"' in out
    assert "<script src" not in out and "<link" not in out and "fetch(" not in out   # no network: nothing loaded


def test_sample_is_marked_and_has_a_rising_area():
    rows = demand.sample(days=28, seed=1)
    assert all(r["jsonPayload"]["sample"] for r in rows)
    rows = [r for r in rows if r["jsonPayload"]["event"] == "ask"]
    t = demand.trend([{**r["jsonPayload"], "_time": demand.parse_time(r["timestamp"])} for r in rows])
    assert "world-models" in [x["term"] for x in t["rising"]["areas"]]
    assert "world-model" in [x["term"] for x in t["rising"]["keywords"]]          # through the agent's extraction
    assert len({a for r in rows for a in r["jsonPayload"]["areas"]}) > 40          # the corpus's areas, not five


# ---------- command line ----------

def test_main_report_json_text_since_and_html(tmp_path, capsys):
    assert demand.main(["report", str(SAMPLE), "--json", "--min-count", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["total"] == 3
    out = tmp_path / "demand.html"
    assert demand.main(["report", str(SAMPLE), "--since", "1d", "--html", str(out)]) == 0
    text = capsys.readouterr().out
    assert "1 questions (last 1 days" in text and "const D =" in out.read_text()


def test_main_sample_then_report(tmp_path, capsys):
    log = tmp_path / "s.jsonl"
    assert demand.main(["sample", str(log), "--days", "14"]) == 0
    assert demand.main(["report", str(log), "--html", str(tmp_path / "p.html")]) == 0
    assert "Sample post" in (tmp_path / "p.html").read_text()
    assert demand.main(["sample", str(log), "--areas", str(tmp_path / "missing.yaml")]) == 0   # built-in areas
    assert {e["jsonPayload"]["areas"][0] for e in map(json.loads, log.read_text().splitlines())
            if e["jsonPayload"].get("areas")} <= set(demand._FALLBACK_AREAS)


def test_main_empty_and_bad_since(tmp_path, capsys):
    assert demand.main(["report", str(write_log(tmp_path, [{"event": "startup"}]))]) == 2
    assert "no /ask entries" in capsys.readouterr().err
    assert demand.main(["report", str(write_log(tmp_path, [{"event": "ask"}])), "--since", "7d"]) == 2
    with pytest.raises(SystemExit):
        demand.main(["report", str(SAMPLE), "--since", "week"])


def test_leaders_rank_matching_repos_by_stars(tmp_path):
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    board = demand.leaders(db, ["rust", "poetry", "zzz"], ["python-packaging", "nowhere"], top=3)
    assert board["as_of"] == "2026-10-14"
    assert [r[0] for r in board["keywords"]["rust"]] == ["old/deaddb", "new/rustdb", "tikv/tikv"]   # not "rustdb" alone
    assert [r[0] for r in board["keywords"]["poetry"]] == ["python-poetry/poetry"]
    assert "zzz" not in board["keywords"] and "nowhere" not in board["areas"]
    assert [r[0] for r in board["areas"]["python-packaging"]] == ["pdm-project/pdm", "python-poetry/poetry", "astral-sh/uv"]
    name, stars, s30, desc = board["areas"]["python-packaging"][0]
    assert stars > 0 and s30 > 0 and desc.startswith("pdm-project/pdm")


def test_leaders_never_show_a_stale_30_day_count_from_a_retained_row(tmp_path):
    # a repo hot today can also have a "retained" row from months ago, whose stars_30d is from then
    import duckdb
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    with duckdb.connect(str(db)) as con:
        rid, s30 = con.execute("SELECT repo_id, stars_30d FROM repo_trend WHERE status = 'hot' AND stars_30d > 0 "
                               "ORDER BY repo_id LIMIT 1").fetchone()
        con.execute("INSERT INTO repo_trend SELECT repo_id, 'stale-area', 'retained', NULL, stars, stars_30d * 100, burst, "
                    "language, description, measured_at - INTERVAL 60 DAY FROM repo_trend WHERE repo_id = ? AND status = 'hot' "
                    "LIMIT 1", [rid])
        con.execute("INSERT INTO repo_meta VALUES (999, 'only/retained', 'stale-area', 'Rust', NULL, now())")
        con.execute("INSERT INTO repo_trend VALUES (999, 'stale-area', 'retained', NULL, 5, 4000, false, 'Rust', 'x', "
                    "TIMESTAMP '2026-08-01')")
    rows = {r[0]: r for r in demand.leaders(db, [], ["stale-area"])["areas"]["stale-area"]}
    hot_name = next(n for n, r in rows.items() if n != "only/retained")
    assert rows[hot_name][2] == s30                                 # today's count, not the retained row's 100x
    assert rows["only/retained"][2] is None                         # no current count: nothing shown


def test_main_html_with_db(tmp_path, capsys):
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    log = write_log(tmp_path, [{"event": "ask", "timestamp": "2026-12-01T00:00:00Z", "keywords": ["poetry"],
                                "areas": ["python-packaging"]}])
    out = tmp_path / "t.html"
    assert demand.main(["report", str(log), "--html", str(out), "--db", str(db)]) == 0
    assert "python-poetry/poetry" in out.read_text()
    with pytest.raises(SystemExit):
        demand.main(["report", str(log), "--html", str(out), "--db", str(tmp_path / "none.duckdb")])


# ---------- feedback ----------

def fb(helpful, session, day, comment=""):
    return {"event": "feedback", "helpful": helpful, "session_id": session, "comment": comment,
            "_time": T0 + timedelta(days=day, hours=1)}


def test_feedback_is_joined_to_the_last_question_of_its_session():
    asks = [ask(day=0, session_id="a", areas=["world-models"], keywords=["genie"]),
            ask(day=2, session_id="a", areas=["llm-agents"], keywords=["agent"]),
            ask(day=1, session_id="b", areas=["world-models"], keywords=["genie"]),
            ask(day=3, session_id="c", areas=["world-models"])]
    notes = demand.feedback_summary(asks, [
        fb(False, "a", 0, "not tracked"),          # rates the world-models question (day 0), not the later one
        fb(True, "a", 2), fb(False, "b", 1, "  "), fb(False, "c", 3, "old numbers"),
        fb(False, "zzz", 4, "no question"), {"event": "feedback", "helpful": "yes", "session_id": "a"}], min_count=2)
    assert notes["rated"] == 5 and notes["unhelpful"] == 4 and notes["unmatched"] == 1
    assert notes["worst_areas"] == [{"term": "world-models", "rated": 3, "unhelpful": 3, "unhelpful_rate": 1.0}]
    assert [r["term"] for r in notes["worst_keywords"]] == ["genie"]
    assert [n["comment"] for n in notes["comments"]] == ["no question", "old numbers", "not tracked"]   # newest first
    text = demand.report(demand.summarize(asks), feedback=notes)
    assert "5 answers rated, 4 not helpful (80%), 1 without their question" in text and "world-models 3/3" in text
    assert demand.feedback_summary([], [])["unhelpful_rate"] is None


def test_read_entries_reads_one_event_at_a_time(tmp_path):
    log = write_log(tmp_path, [{"event": "ask", "session_id": "s"}, {"jsonPayload": {"event": "feedback",
                     "session_id": "s", "helpful": False}, "timestamp": "2026-12-01T00:00:00Z"}])
    assert len(demand.read_entries(log)) == 1
    (f,) = demand.read_entries(log, "feedback")
    assert f["helpful"] is False and f["_time"].day == 1


def test_sample_has_feedback_and_report_shows_it(tmp_path, capsys):
    log = tmp_path / "s.jsonl"
    assert demand.main(["sample", str(log)]) == 0
    assert demand.read_entries(log, "feedback")
    assert demand.main(["report", str(log), "--since", "7d"]) == 0
    assert "answers rated" in capsys.readouterr().out
    assert demand.main(["report", str(log), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["feedback"]["rated"] > 0


def test_page_has_an_embedded_mode():
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    assert 'has("embed")' in out and "fomo-trends-height" in out
    assert "toLocaleDateString(undefined" not in out and 'toLocaleDateString("en-US"' in out      # English dates



def test_hot_lists_follow_the_pipelines_rank_and_the_content_filter(tmp_path, capsys):
    hot = tmp_path / "hot.json"
    hot.write_text(json.dumps({"data_version": "v2", "generated_at": "2026-12-13", "hot": {"world-models": [
        {"rank": 2, "repo_name": "b/two", "stars": 50, "stars_30d": 9, "description": "second"},
        {"rank": 1, "repo_name": "a/one", "stars": 10, "stars_30d": 30, "description": "an nsfw thing"},
        {"rank": None, "repo_name": "c/seed", "stars": 999, "stars_30d": 1, "description": None},
        {"rank": 3, "repo_name": "x/nsfw-prompts", "stars": 5, "stars_30d": 5, "description": "d"}]}}))
    lists = demand.hot_lists(hot)
    assert lists["data_version"] == "v2"
    assert lists["areas"]["world-models"] == [["a/one", 10, 30, ""], ["b/two", 50, 9, "second"], ["c/seed", 999, 1, ""]]
    data = demand.page_data([ask(day=0, areas=["world-models"])], hot=hot)
    assert data["leaders"]["areas_hot"] and data["leaders"]["keywords"] == {}
    log = write_log(tmp_path, [{"event": "ask", "timestamp": "2026-12-01T00:00:00Z", "areas": ["world-models"]}])
    assert demand.main(["report", str(log), "--html", str(tmp_path / "p.html"), "--hot", str(hot)]) == 0
    assert "b/two" in (tmp_path / "p.html").read_text()
    with pytest.raises(SystemExit):
        demand.main(["report", str(log), "--html", str(tmp_path / "p.html"), "--hot", str(tmp_path / "none.json")])



# ---------- what reaches the page is filtered and safe ----------

def test_normalise_drops_filtered_terms_bad_names_and_unsafe_links():
    e = demand.normalise({"keywords": ["nsfw", "Agents", "jailbreak"], "repos": ["ok/repo", "x/nsfw-gen", "not a repo"],
                          "areas": ["world-models", "<b>x</b>"], "comment": "this is porn",
                          "posts": [{"title": "Show HN: fine", "url": "javascript:alert(1)"},
                                    {"title": "uncensored model", "url": "https://x.io"},
                                    {"title": "Good", "url": "https://news.ycombinator.com/item?id=1"}, 7]})
    assert e["keywords"] == ["agent"] and e["repos"] == ["ok/repo"] and e["areas"] == ["world-models"]
    assert e["posts"] == [{"title": "Show HN: fine", "url": ""},
                          {"title": "Good", "url": "https://news.ycombinator.com/item?id=1"}]
    assert e["comment"] == demand.WITHHELD and demand.normalise(e) == e                 # twice changes nothing


def test_filtered_content_never_reaches_the_report_or_the_page():
    entries = [ask(day=1, keywords=["nsfw", "genie"], areas=["world-models"], posts=["NSFW post", "Fine post"],
                   session_id="s")] * 5
    s = demand.summarize(entries)
    assert s["top_keywords"] == [("genie", 5)] and s["top_posts"] == [("Fine post", 5)]
    notes = demand.feedback_summary(entries, [fb(False, "s", 2, "porn everywhere")])
    assert notes["comments"][0]["comment"] == demand.WITHHELD
    out = demand.page(demand.page_data(entries))
    assert "nsfw" not in out.lower() and "genie" in out


def test_safe_url_accepts_only_plain_http_addresses():
    assert demand.safe_url("https://github.com/a/b") == "https://github.com/a/b"
    for bad in ("javascript:alert(1)", "data:text/html,x", "//evil.io", "https://x.io/\"onmouseover=1", "ftp://x", None, 3):
        assert demand.safe_url(bad) == ""


def test_embedded_json_cannot_end_the_script_and_reads_back():
    data = {"t": "</script><script>alert(1)</script> & <!-- \u2028 \u2029 ' \""}
    text = demand.embed_json(data)
    assert not set("<>&") & set(text) and "\u2028" not in text and "\u2029" not in text
    assert json.loads(text) == data
    page = demand.page({"end": None, "days": 30, "sample": False, "posts": [["</script>", "javascript:x"]],
                        "rows": [], "leaders": None})
    assert page.count("</script>") == 2          # only the page's own two: the theme before the first paint, the page


def test_sample_page_says_the_data_is_simulated(tmp_path):
    out = demand.page(demand.page_data([ask(day=1, keywords=["x"], sample=True)]))
    assert '"sample":true' in out and "Simulated questions and cited posts are for demonstration, not real visitor activity." in out
    assert "Sample cited posts (simulated)" in out


def test_leaders_name_the_snapshots_data_release(tmp_path):
    import duckdb
    from agent.fakes import build_fake_db
    db = build_fake_db(tmp_path / "fomo.duckdb", schema=SCHEMA)
    assert demand.leaders(db, [], [])["data_version"] is None         # a synthetic snapshot names no release
    with duckdb.connect(str(db)) as con:
        con.execute("INSERT INTO export_meta VALUES (TIMESTAMP '2026-12-14', 'v3-x', '')")
    assert demand.leaders(db, [], [])["data_version"] == "v3-x"
    assert demand.page_data([ask(day=1, keywords=["poetry"])], db=db)["leaders"]["data_version"] == "v3-x"


# ---------- the page's look: one theme and one logo with the main page ----------

def test_sample_page_never_reads_as_what_visitors_asked():
    out = demand.page(demand.page_data([ask(day=1, keywords=["x"], sample=True)]))
    assert "if (D.sample)" in out and "not real visitor activity" in out          # said in full view, only for a sample
    assert 'role="note"' in out and "What our users care about" not in out


def test_page_shares_the_main_pages_theme_and_reports_no_progress():
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    head = out.split("<style>")[0]
    assert 'localStorage.getItem("fomo-theme")' in head and '"data-theme"' in head    # before the first paint
    assert ":root[data-theme=light]" in out and "prefers-color-scheme" in head         # the system's setting by default
    assert '"fomo-theme"' in out.split("</style>")[1] and "pointermove" in out          # a later change; touch as well as mouse


def test_page_logo_is_the_frontends_logo():
    """The page draws the logo inline so it loads nothing; the drawing is the frontend's file, shape for shape."""
    import re
    svg = Path(__file__).resolve().parents[3] / "src" / "frontend" / "public" / "logo" / "fomosavior_logo_pill_eyes.svg"
    if not svg.is_file():
        pytest.skip("src/frontend is not available next to src/training")
    shape = re.compile(r"<(?:polyline|circle|rect|polygon|path|ellipse)\b[^>]*/>")
    theirs, ours = shape.findall(svg.read_text(encoding="utf-8")), shape.findall(demand._LOGO)
    assert len(theirs) >= 5 and ours == theirs
    assert re.search(r'viewBox="([^"]+)"', demand._LOGO).group(1) == re.search(r'viewBox="([^"]+)"', svg.read_text(encoding="utf-8")).group(1)
    assert "<script" not in demand._LOGO and "href" not in demand._LOGO and "url(" not in demand._LOGO
    assert demand._LOGO in demand.page(demand.page_data([ask(day=0, keywords=["x"])]))


def test_page_keeps_the_main_pages_width_and_header():
    """One scale with the main page (src/frontend/src/styles.css): the same content width, margins and logo height,
    so the page in the frame at the main page's foot lines up with the cards above it."""
    import re
    css = Path(__file__).resolve().parents[3] / "src" / "frontend" / "src" / "styles.css"
    if not css.is_file():
        pytest.skip("src/frontend is not available next to src/training")
    styles = css.read_text(encoding="utf-8")
    page = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    width = re.search(r"--page-w: (\d+px);", styles).group(1)
    gutter = re.search(r"--gutter: ([^;]+);", styles).group(1).replace(" ", "")
    assert f"--page-w:{width};" in page and f"--gutter:{gutter};" in page
    assert "main{max-width:calc(var(--page-w) + 2*var(--gutter));" in page
    assert ".top-in{max-width:calc(var(--page-w) + 2*var(--gutter));" in page
    logo = re.search(r"\.logo-svg \{[^}]*height: (\d+px);", styles).group(1)
    assert f".logo{{display:block;height:{logo};" in page


def test_page_ranks_by_default_and_keeps_the_word_cloud_as_the_other_view():
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    assert '<button type="button" data-v="ranked" aria-pressed="true">Ranked</button>' in out
    assert '<button type="button" data-v="cloud" aria-pressed="false">Word cloud</button>' in out
    assert '<div id="cloud-box" hidden>' in out and 'id="asked"' in out and 'id="rising"' in out
    assert 'id="kind"' in out and 'id="win"' in out                       # the filters stay
    assert 'id="chips"' not in out                                        # the ranked list picks a word now


def test_page_uses_the_main_pages_colours_and_one_accent():
    """No rainbow: the cloud is drawn in neutral steps with the followed word in the accent, stars are neutral,
    and the amber is only the demo dot. The tokens are the main page's, in both themes."""
    import re
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    assert not re.search(r"--w[1-6]:|--star:|PAL\b|linear-gradient", out)
    assert "#cloud .f1{color:var(--muted)}#cloud .f2{color:var(--fg-2)}#cloud .f3{color:var(--fg)}#cloud .sel{color:var(--accent)}" in out
    assert ".stars{color:var(--fg-2)}" in out and ".g.pos{color:var(--accent)}" in out
    assert out.count("var(--warn)") == 1 and ".dot{" in out
    css = Path(__file__).resolve().parents[3] / "src" / "frontend" / "src" / "styles.css"
    if not css.is_file():
        pytest.skip("src/frontend is not available next to src/training")
    styles = css.read_text(encoding="utf-8")
    pairs = {"bg": "bg", "surface": "surface", "surface-2": "surface-2", "border": "line", "border-strong": "line-2",
             "text": "fg", "text-2": "fg-2", "muted": "muted", "accent": "accent", "accent-ink": "accent-ink"}
    dark, light = styles.split(':root[data-theme="light"]', 1)
    page_dark, page_light = out.split(":root[data-theme=light]", 1)
    for theirs, ours in pairs.items():
        for main, trends in ((dark, page_dark), (light, page_light)):
            value = re.search(rf"--{theirs}: (#[0-9a-f]+);", main).group(1)
            short = value if len(value) != 7 or value[1::2] != value[2::2] else "#" + value[1::2]   # #ffffff -> #fff
            assert re.search(rf"--{ours}:({value}|{short})[;}}]", trends), (theirs, value)


def test_page_names_the_charts_calculation():
    """Each point counts the questions in the chosen window up to it: a rolling total, never daily counts."""
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    assert "a rolling ${span[win]} total, every 6 hours" in out
    assert 'span = {24:"24-hour", 72:"3-day", 168:"7-day"}' in out
    assert "per day" not in out.lower() and "daily" not in out.lower()


def test_page_folds_the_cited_posts_and_marks_demo_data_in_words():
    out = demand.page(demand.page_data([ask(day=0, keywords=["x"])]))
    assert '<details class="posts"><summary id="posts-title">Most cited posts</summary>' in out   # closed, real data
    assert '<div class="demo" id="sample" role="note" hidden><span class="demo-label"><span class="dot" aria-hidden="true"></span>Demo data</span>' in out
    assert ".demo{" in out and "background:var(--surface-2)" in out and "--warn-soft" not in out
    assert '<span class="sr">no data</span>' in out and '"+0"' in out    # missing and zero 30-day counts


def test_a_cut_description_ends_in_an_ellipsis():
    assert demand.shorten("short") == "short" and demand.shorten("x" * 100) == "x" * 100
    cut = demand.shorten("word " * 40)
    assert len(cut) <= 100 and cut.endswith("…") and not cut[:-1].endswith(" ")
