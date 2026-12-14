"""The projection of question counts (training/forecast.py): counting, methods, the rolling-origin backtest, the
intervals and what the page gets. Statistics only: no model, no network."""
import json
import math
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from training import demand, forecast as F

DAY = F.DAY
ORIGIN = int(datetime(2026, 12, 13, 17, 11, tzinfo=timezone.utc).timestamp())


def rows_from(counts: dict[str, list[int]], origin: int = ORIGIN, kind: str = "keywords") -> list[list]:
    """Page rows with counts[term][i] questions in period i (oldest first) of the periods before `origin`, each
    question in the middle of its period."""
    n = max(len(v) for v in counts.values())
    rows = []
    for term, values in counts.items():
        for i, c in enumerate(values):
            t = origin - (n - 1 - i) * DAY - DAY // 2
            for _ in range(c):
                rows.append([t, [term] if kind == "keywords" else [], [term] if kind == "areas" else [], []])
    return sorted(rows, key=lambda r: r[0])


@pytest.fixture(scope="module")
def sample_entries(tmp_path_factory):
    path = tmp_path_factory.mktemp("sample") / "sample.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in demand.sample()), encoding="utf-8")
    return demand.read_entries(path)


# ---------- counting ----------

def test_questions_land_in_the_24_hour_period_that_holds_them():
    start = ORIGIN - 3 * DAY
    rows = [[ORIGIN, ["a"], ["x"], []],                       # the origin itself: the last period
            [ORIGIN - DAY + 1, ["a"], [], []],                # just inside the last period
            [ORIGIN - DAY, ["a", "a", "b"], [], []],          # (origin - 24 h, origin] is open on the left: the period before
            [ORIGIN - 3 * DAY + 1, ["b"], ["x"], []],         # the first period
            [ORIGIN - 3 * DAY, ["b"], [], []],                # before the log's first whole period: left out
            [ORIGIN + 1, ["a"], [], []]]                      # after the origin: never counted
    kw = F.count_series(rows, ORIGIN, start, "keywords")
    assert kw == {"a": [0, 1, 2], "b": [1, 1, 0]}             # "a" twice in one question counts once
    assert F.count_series(rows, ORIGIN, start, "areas") == {"x": [1, 0, 1]}


def test_a_period_the_log_did_not_cover_is_missing_not_zero():
    start = ORIGIN - 3 * DAY - 7 * 3600                       # 3 whole periods; the partial one before is dropped
    gap = (ORIGIN - 2 * DAY + 3600, ORIGIN - 2 * DAY + 7200)  # one hour without a log, inside the middle period
    rows = [[ORIGIN - 2 * DAY - 100, ["a"], [], []], [ORIGIN - DAY // 2, ["b"], [], []],
            [ORIGIN - 2 * DAY + 5000, ["a"], [], []]]         # inside the gap's period: not counted
    assert F.period_edges(ORIGIN, start) == [True, True, True]
    assert F.period_edges(ORIGIN, start, [gap]) == [True, False, True]
    s = F.count_series(rows, ORIGIN, start, "keywords", [gap])
    assert s == {"a": [1, None, 0], "b": [0, None, 1]}        # 0 where observed and nobody asked, None where unknown
    assert F.period_edges(ORIGIN, ORIGIN + 1) == [] and F.count_series(rows, ORIGIN, ORIGIN - 100, "keywords") == {}


def test_a_series_qualifies_only_with_enough_observed_days_and_questions():
    assert F.qualifies([1] * 13 + [None] * 5) == "history"   # a missing day is not an observed day
    assert F.qualifies([0] * 20) == "zero"
    assert F.qualifies([0] * 11 + [3, 3, 3]) == "sparse"
    assert F.qualifies([0] * 10 + [5, 5]) == "history"
    assert F.qualifies([0] * 4 + [1] * 10) is None


# ---------- methods ----------

SERIES = [[0] * 20, [0] * 19 + [1], [5, 4, 3, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0], [1, None, 3, 0, None, 2, 2, 1, 0, 4, 1, 1, 0, 2],
          [10] * 14, list(range(14)), [0, 0, 9, 0, 0, 0, 0, 0, 9, 0, 0, 0, 0, 0, 0, 9]]


@pytest.mark.parametrize("method", list(F.METHODS))
@pytest.mark.parametrize("y", SERIES)
def test_every_method_gives_finite_non_negative_values_of_the_right_length(method, y):
    for h in (1, 3, 7):
        values, fit = F.forecast(method, y, h)
        assert len(values) == h and all(math.isfinite(v) and v >= 0 for v in values)
        assert isinstance(fit, dict)


def test_methods_by_hand():
    y = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    assert F.forecast("naive", y, 3)[0] == [14.0] * 3
    assert F.forecast("seasonal_naive", y, 8)[0] == [8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 8.0]   # a week back
    assert F.forecast("moving_average", y, 2)[0] == [11.0, 11.0]          # the last 7: 8..14
    assert F.forecast("mean", y, 1)[0] == [7.5]
    assert F.forecast("ses", [4] * 14, 3)[0] == [4.0] * 3
    level, fit = F.forecast("ses", [0, 3] * 7, 1)
    assert fit["alpha"] in F.ALPHAS and 0 <= level[0] <= 3
    up = F.forecast("holt_damped", y, 7)[0]
    assert up[0] > 14 and all(b > a for a, b in zip(up, up[1:]))         # follows the trend
    assert up[-1] - up[-2] < up[1] - up[0]                                # which fades (damped)
    down = F.forecast("holt_damped", list(range(13, -1, -1)), 7)[0]
    assert min(down) == 0.0                                               # a falling trend stops at zero


def test_a_missing_day_is_skipped_never_read_as_zero():
    y = [2, 2, None, 2, 2, None, 2, 2, 2, 2, 2, 2, 2, 2, None, 2]
    dense = [v for v in y if v is not None]
    for m in ("naive", "mean", "moving_average", "ses", "holt_damped"):
        assert F.forecast(m, y, 3)[0] == F.forecast(m, dense, 3)[0] == [2.0] * 3, m
    assert F.forecast("seasonal_naive", [5, 1, 1, 1, 1, 1, 1, 1, None, 1, 1, 1, 1, 1, 1], 1)[0] == [1.0]   # y[-7] is gone: y[-14]
    with_none = [9] + [None] * 6 + [1] * 13
    assert F.forecast("seasonal_naive", with_none, 1)[0] == [1.0]


def test_ses_is_level_only_and_prefers_the_smaller_constant_on_a_tie():
    values, fit = F.forecast("ses", [3] * 20, 7)
    assert values == [3.0] * 7 and fit["alpha"] == min(F.ALPHAS)       # every constant fits a flat series exactly


# ---------- intervals ----------

def poisson_cdf(k, mu):
    return sum(math.exp(-mu) * mu ** i / math.factorial(i) for i in range(k + 1))


def test_poisson_interval_holds_at_least_its_level():
    assert F.poisson_interval(0) == (0, 0)
    assert F.poisson_interval(1) == (0, 2)
    assert F.poisson_interval(10) == (6, 14)
    for mu in (0.05, 0.4, 1.3, 2.5, 7.0, 16.9, 40.0):
        lo, hi = F.poisson_interval(mu)
        held = poisson_cdf(hi, mu) - (poisson_cdf(lo - 1, mu) if lo > 0 else 0)
        assert held >= F.LEVEL and lo <= mu <= hi + 1
    lo, hi = F.poisson_interval(1000)                                     # beyond exp's range: the normal approximation
    assert 950 < lo < 1000 < hi < 1050


# ---------- backtest ----------

def test_the_backtest_never_shows_a_method_the_future(monkeypatch):
    seen = []
    original = F.METHODS["naive"]

    def spy(y, h):
        seen.append(list(y))
        return original(y, h)

    monkeypatch.setitem(F.METHODS, "naive", spy)
    y = [1, 2, 0, 1, 3, 1, 0, 2, 1, 1, 2, 0, 1, 2, 1, 0, 3, 2, 1, 1]
    F.backtest({"keywords": {"a": y}}, methods=("naive",))
    assert seen and all(h == y[:len(h)] for h in seen)                    # every history is a prefix
    assert sorted(len(h) for h in seen) == list(range(F.MIN_DAYS, len(y)))
    # the future after an origin can be anything: the forecast made there does not change
    seen.clear()
    F.backtest({"keywords": {"a": y[:16] + [99, 99, 99, 99]}}, methods=("naive",))
    assert [h for h in seen if len(h) <= 16] == [y[:n] for n in range(F.MIN_DAYS, 17)]


def test_whether_a_term_is_evaluated_is_decided_from_its_past_only():
    late = [0] * 18 + [6, 6, 6, 6]                       # qualifies only once its questions are in the history
    res = F.backtest({"keywords": {"late": late}})
    naive = res["metrics"]["all"]["naive"]
    assert naive[1]["n"] == 2 and 3 not in naive         # origins 20 and 21 (20 periods of history hold 12 questions)


def test_targets_that_were_not_observed_are_skipped():
    y = [1] * 16 + [None, 1, 1]
    res = F.backtest({"areas": {"a": y}}, methods=("naive", "mean"))
    m = res["metrics"]["areas"]["naive"]
    assert m[1]["n"] == 4                                  # origins 14..18 but 16, whose next day is unknown
    assert m[2]["n"] == 2 and 3 not in m                   # two days: 14 and 17; every 3-day target holds the gap or runs out
    assert res["metrics"]["all"]["mean"][1]["mae"] == 0.0


def test_errors_and_coverage_by_hand():
    y = [1] * 14 + [3]
    res = F.backtest({"keywords": {"a": y}}, methods=("naive",))
    m = res["metrics"]["keywords"]["naive"][1]
    assert m == {"n": 1, "mae": 2.0, "rmse": 2.0, "coverage": 0.0}         # 1 forecast, 3 seen: outside (0, 2)


def test_choose_prefers_a_simpler_candidate_and_never_the_reference():
    def metrics(maes):
        return {m: {h: {"n": 100, "mae": v * h, "rmse": v * h, "coverage": 0.8} for h in F.HORIZONS} for m, v in maes.items()}
    m = metrics({"naive": 1.0, "seasonal_naive": 0.9, "mean": 0.2, "moving_average": 0.7, "ses": 0.6, "holt_damped": 0.595})
    method, score = F.choose(m)
    assert method == "ses" and score["mean"] < score["ses"]               # holt is within 2 % of ses: the simpler one
    m2 = metrics({"naive": 1.0, "seasonal_naive": 0.9, "mean": 0.2, "moving_average": 0.7, "ses": 0.6, "holt_damped": 0.5})
    assert F.choose(m2)[0] == "holt_damped"
    few = {k: {h: {**v, "n": F.MIN_CASES - 1} for h, v in hs.items()} for k, hs in m.items()}
    assert F.choose(few) == (None, {}) and F.choose({}) == (None, {})


def test_the_intervals_are_checked_on_the_targets_the_page_shows():
    """Each window ending d days after the origin, its projected part only: for the 24-hour window the single day
    d (not the total of the next d days), for the 7-day window the next d days (the errors' own targets)."""
    y = [1] * 14 + [0, 5, 1]
    res = F.backtest({"keywords": {"a": y}}, methods=("naive",))
    win = res["windows"]["keywords"]["naive"]
    # origins 14 (forecast 1 a day, interval (0, 2)), 15 (forecast 0, (0, 0)) and 16 (forecast 5, (2, 8))
    assert win[24][1] == {"n": 3, "coverage": 1 / 3}          # day 1: 0 held at 14; 5 not at 15, 1 not at 16
    assert win[24][2] == {"n": 2, "coverage": 0.0}            # day 2 alone: 5 from 14, 1 from 15
    assert win[24][3] == {"n": 1, "coverage": 1.0}            # day 3 alone: 1 from 14, inside (0, 2)
    errors = res["metrics"]["keywords"]["naive"]
    assert errors[3]["coverage"] == 0.0                       # the 3-day total from 14 (6) is outside (1, 5)
    assert {d: v for d, v in win[168].items()} == {h: {"n": v["n"], "coverage": v["coverage"]} for h, v in errors.items()}
    assert win[72][3] == win[168][3] and 4 not in win[72]     # the 3-day window 4 days on needs days 2..4: not there


def test_intervals_need_coverage_and_enough_cases_in_every_window_at_every_day():
    good = {"ses": {hours: {d: {"n": 50, "coverage": 0.76} for d in range(1, 8)} for hours in F.WINDOWS}}
    assert F.intervals_hold(good, "ses") == {24: True, 72: True, 168: True}
    low = {"ses": {**good["ses"], 24: {**good["ses"][24], 5: {"n": 50, "coverage": 0.74}}}}
    few = {"ses": {**good["ses"], 168: {**good["ses"][168], 7: {"n": F.MIN_CASES - 1, "coverage": 0.9}}}}
    gone = {"ses": {h: v for h, v in good["ses"].items() if h != 72}}
    assert F.intervals_hold(low, "ses") == {24: False, 72: True, 168: True}
    assert F.intervals_hold(few, "ses")[168] is False and F.intervals_hold(gone, "ses")[72] is False
    assert not any(F.intervals_hold({}, "ses").values())


# ---------- the page's numbers ----------

def test_projected_windows_hold_the_observed_days_then_the_projected_ones():
    y = [0] * 11 + [1, 2, 4]
    values = [1.5] * 7
    w = F.project(y, values, True)
    assert set(w) == {"24", "72", "168"}
    assert w["72"]["last"] == 7 and w["168"]["last"] == 7 and w["24"]["last"] == 4
    d1, d3 = w["72"]["p"][0], w["72"]["p"][2]
    assert d1[0] == 2 + 4 + 1.5 and d3[0] == 4.5                           # 2 observed days + 1 projected; then 3 projected
    lo, hi = F.poisson_interval(1.5)
    assert d1[1:3] == [6 + lo, 6 + hi]
    assert w["24"]["p"][0] == [1.5, lo, hi, 1 if 4 < lo else -1 if 4 > hi else 0]
    assert all(p[1] <= p[0] <= p[2] + 1 for k in w for p in w[k]["p"])
    plain = F.project(y, values, False)
    assert all(p[1:] == [None, None, None] for k in plain for p in plain[k]["p"])
    assert "168" not in F.project([1] * 13 + [None] + [1] * 6, values, True)   # a latest total that is not known is not shown


def test_labels_compare_the_latest_total_with_the_interval():
    y = [2] * 14 + [9]
    w = F.project(y, [2.0] * 7, True)["24"]["p"]
    assert w[0][3] == -1                                                   # 9 seen, about 2 expected: falling
    assert F.project([2] * 14 + [0], [6.0] * 7, True)["24"]["p"][0][3] == 1
    assert F.project([2] * 15, [2.0] * 7, True)["24"]["p"][0][3] == 0


def test_the_sample_projection_is_reproducible_and_matches_the_chart(sample_entries):
    one = demand.page_data(sample_entries, projection=True)
    two = demand.page_data(sample_entries, projection=True)
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)
    P = one["projection"]
    assert P["status"] == "ok" and P["sample"] is True and P["method"] in F.CANDIDATES
    assert P["origin"] == one["end"] and P["from"] == P["origin"] - P["periods"] * DAY and P["observed"] == P["periods"]
    assert P["keywords"] and P["areas"] and set(P["intervals"]) == {"keywords", "areas"}
    for kind in F.KINDS:                       # a kind's band needs every window the page shows
        held = P["backtest"]["held"][kind]
        assert set(held) == {"24", "72", "168"} and P["intervals"][kind] == all(held.values())
        assert all(len(c) == F.MAX_H for c in P["backtest"]["coverage"][kind].values())
    rows = one["rows"]
    for kind, idx in F.KINDS.items():
        for term, info in P[kind].items():
            assert info["n"] >= F.MIN_EVENTS
            for hours, w in info["w"].items():
                # the latest total is the chart's last point: questions in (origin - window, origin], counted afresh
                assert w["last"] == sum(1 for r in rows if P["origin"] - int(hours) * 3600 < r[0] <= P["origin"] and term in r[idx])
                assert len(w["p"]) == F.MAX_H
                for mean, lo, hi, label in w["p"]:
                    assert math.isfinite(mean) and mean >= 0
                    assert (lo is None) == (not P["intervals"][kind]) and (label is None) == (lo is None)
                    if lo is not None:
                        assert lo <= mean <= hi + 1 and label in (-1, 0, 1)
    assert set(P[kind]) <= {t for r in rows for t in r[F.KINDS[kind]]}


def test_page_data_without_the_projection_is_what_it_was(sample_entries):
    plain = demand.page_data(sample_entries)
    full = demand.page_data(sample_entries, projection=True)
    assert "projection" not in plain and {k: v for k, v in full.items() if k != "projection"} == plain


def test_a_log_too_short_to_compare_methods_says_so():
    entries = [{"event": "ask", "keywords": ["mcp"], "areas": ["agent-skills-mcp"], "_time": datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
                + timedelta(hours=7 * i)} for i in range(30)]
    P = demand.page_data(entries, projection=True)["projection"]
    assert P["status"] == "insufficient" and "Too little history" in P["reason"] and "keywords" not in P


def test_the_observed_stretch_lies_inside_the_simulators_own_window(sample_entries):
    """Missing and zero are told apart by when the log was written, not by where questions happen to be: for the
    simulated log every period counted lies inside the simulator's window [SAMPLE_END - 30 days, SAMPLE_END), on
    each of whose days it wrote questions, and the period left out begins before that window."""
    data = demand.page_data(sample_entries, projection=True)
    P, rows = data["projection"], data["rows"]
    s0, s1 = int((demand.SAMPLE_END - timedelta(days=30)).timestamp()), int(demand.SAMPLE_END.timestamp())
    assert s0 <= rows[0][0] and rows[-1][0] < s1
    assert s0 <= P["from"] and P["origin"] <= s1 and P["observed"] == P["periods"]
    assert P["from"] - DAY < s0                                            # the partial period before: left out
    for kind in F.KINDS:                                                   # the simulator's start gives the same counts
        assert F.count_series(rows, P["origin"], s0, kind) == F.count_series(rows, P["origin"], rows[0][0], kind)
    per = [sum(1 for r in rows if P["origin"] - (j + 1) * DAY < r[0] <= P["origin"] - j * DAY) for j in range(P["periods"])]
    assert min(per) > 0                                                    # questions in every period: no pause inside


def test_an_area_nobody_asked_about_gets_no_series_and_no_projection(sample_entries):
    """The simulated log draws from every area of config/areas.yaml, but a rarely drawn one can go unasked (with
    seed 0 one of the 63 does, so the backtest sees 62). Such an area has no series and no projection, and no area is
    lost to a name the taxonomy does not know."""
    taxonomy = set(demand.sample_areas())
    data = demand.page_data(sample_entries, projection=True)
    P, rows = data["projection"], data["rows"]
    asked = {a for r in rows for a in r[2]}
    assert asked <= taxonomy
    series = F.count_series(rows, P["origin"], P["from"], "areas")
    assert set(series) == {a for r in rows if P["from"] < r[0] <= P["origin"] for a in r[2]}
    never = taxonomy - asked
    assert not (never & set(series)) and not (never & set(P["areas"]))
    gone = F.count_series([r for r in rows if "world-models" not in r[2]], P["origin"], P["from"], "areas")
    assert "world-models" not in gone and {a: v for a, v in series.items() if a != "world-models"} == gone


def test_the_log_is_known_from_its_first_question_or_from_the_pages_cut():
    t0 = datetime(2026, 10, 1, tzinfo=timezone.utc)
    entries = [{"event": "ask", "keywords": ["x"], "_time": t0 + timedelta(hours=5 * i)} for i in range(300)]
    P = demand.page_data(entries, projection=True)["projection"]
    assert P["periods"] == demand.PAGE_DAYS + 7                            # a longer log: every period on the page is whole
    short = demand.page_data(entries[-100:], projection=True)["projection"]
    assert short["periods"] == (short["origin"] - int(entries[-100]["_time"].timestamp())) // DAY


def test_the_projection_calls_no_model_and_no_network(sample_entries, monkeypatch):
    src = Path(F.__file__).read_text(encoding="utf-8")
    for name in ("genai", "vertexai", "openai", "anthropic", "agent.llm", "requests", "urllib.request", "http.client", "socket"):
        assert f"import {name}" not in src and f"from {name}" not in src, name

    def refuse(*args, **kwargs):
        raise AssertionError("the projection tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert demand.page_data(sample_entries, projection=True)["projection"]["status"] == "ok"
    code = ("import sys, training.forecast, training.demand; "
            "bad = [m for m in sys.modules if m.startswith(('google.genai', 'vertexai', 'openai', 'agent.llm', 'agent.workflow'))]; "
            "print(bad); sys.exit(1 if bad else 0)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


# ---------- the page ----------

def test_the_page_starts_with_the_projection_off_and_says_it_is_illustrative(sample_entries):
    out = demand.page(demand.page_data(sample_entries, projection=True))
    assert '<button type="button" class="switch" id="proj" role="switch" aria-checked="false">' in out
    assert '<div class="proj-bar" id="proj-bar" hidden>' in out and 'id="hor" role="group" aria-label="Projection horizon" hidden' in out
    for h, name in ((1, "1 day"), (3, "3 days"), (7, "7 days")):
        assert f'aria-label="Project {name} ahead">{name}</button>' in out
    assert "Illustrative forecast based on simulated question activity. Not a prediction of actual user demand." in out
    assert "Simulated questions and cited posts are for demonstration, not real visitor activity." in out   # the demo note stays
    assert '"projection":{' in out.split("const D =")[1].split(";\n")[0]
    assert "per day" not in out.lower() and "daily" not in out.lower()   # the chart's points are rolling totals
    assert out.count('role="note"') == 1                                  # one notice in the page's header, as before
    assert "Projected, not observed" in out and "Observed: " in out        # what the pointer is on, in words
    assert "Nominal 80% interval" in out and "nominal ${lvl}% interval" in out   # the band's coverage is nominal
    assert "not a trend the method found" in out                          # a label is a change from the latest total
    assert "a product decision, taken after the first backtest" in out and "not an empirical result" in out
    assert "there is no separate test set" in out


def test_a_page_written_without_the_projection_keeps_it_hidden(sample_entries):
    out = demand.page(demand.page_data(sample_entries))
    assert '"projection"' not in out.split("const D =")[1].split(";\n")[0]
    assert "const P = D.projection || null" in out and "if (P){" in out and '<div class="proj-bar" id="proj-bar" hidden>' in out


def test_the_committed_page_holds_the_projection_of_its_own_rows():
    """public/trends.html is written with --projection: its numbers are the ones its embedded rows give again."""
    page_file = Path(__file__).resolve().parents[3] / "src" / "frontend" / "public" / "trends.html"
    if not page_file.is_file():
        pytest.skip("src/frontend is not available next to src/training")
    page = page_file.read_text(encoding="utf-8")
    data = json.loads(page.split("const D = ", 1)[1].split(";\n", 1)[0])
    P = data.get("projection")
    assert P, "public/trends.html was written without --projection"
    again = F.page_projection(data["rows"], data["end"], P["from"], data["sample"])
    assert json.loads(json.dumps(again)) == P
    if data["sample"]:
        assert P["sample"] and "Illustrative forecast based on simulated question activity." in page
    # an area with a list on the page but no series was never asked about in the log (62 of the 63 areas here)
    hot = set((data.get("leaders") or {}).get("areas") or {})
    series = F.count_series(data["rows"], P["origin"], P["from"], "areas")
    missing = hot - set(series)
    assert all(not any(a in r[2] for r in data["rows"]) for a in missing) and not (missing & set(P["areas"]))


# ---------- command line ----------

def test_backtest_command_names_the_simulated_data_and_the_choice(tmp_path, capsys):
    log = tmp_path / "sample.jsonl"
    assert demand.main(["sample", str(log)]) == 0
    capsys.readouterr()
    assert F.main(["backtest", str(log)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("SIMULATED questions") and "not evidence of real-world accuracy" in out
    assert "chosen: " in out and "(reference, never chosen)" in out and "MAE 1d" in out
    assert "there is no held-out data" in out and "not an empirical result" in out
    assert "lower error than ses: mean" in out                             # said, not hidden: the reference did better
    assert "24-hour window" in out and "3-day window" in out and "-> band shown for keywords" in out
    assert F.main(["backtest", str(log), "--json"]) == 0
    meta = json.loads(capsys.readouterr().out)
    assert meta["status"] == "ok" and "keywords" not in meta and meta["sample"] is True
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert F.main(["backtest", str(empty)]) == 2


def test_report_writes_the_projection_only_when_asked(tmp_path, capsys):
    log = tmp_path / "sample.jsonl"
    demand.main(["sample", str(log)])
    plain, full = tmp_path / "plain.html", tmp_path / "full.html"
    assert demand.main(["report", str(log), "--html", str(plain)]) == 0
    assert demand.main(["report", str(log), "--html", str(full), "--projection"]) == 0
    def data(p):
        return json.loads(p.read_text(encoding="utf-8").split("const D = ", 1)[1].split(";\n", 1)[0])

    assert "projection" not in data(plain) and data(full)["projection"]["status"] == "ok"
    assert {k: v for k, v in data(full).items() if k != "projection"} == data(plain)
