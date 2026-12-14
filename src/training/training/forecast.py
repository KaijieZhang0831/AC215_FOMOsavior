"""Projection of question counts for the trends page: how many questions will mention a keyword or an area in the
next 1 to 7 days, from the same log the page is written from. Statistics only: no model, no network, no randomness.

    python -m training.forecast backtest LOG.jsonl [--json]

`backtest` prints the comparison of the candidate methods on that log (rolling origin, below) and the method the
page would use. `python -m training.demand report LOG.jsonl --html OUT --projection` puts the projection itself
into the page.

Steps, each a function below:

1. Count (`count_series`). The log's questions are counted in 24-hour periods that end at the forecast origin, the
   time of the last question on the page (the same "now" the page's chart ends at), so period 0 is
   (origin - 24 h, origin], period 1 the 24 hours before, and so on. All times are Unix seconds (UTC): no
   calendar days, no time zones, no daylight-saving steps. A period is *observed* only when it lies wholly inside
   the stretch the log is known to cover (from the first question on the page, or from the page's own cut when
   the log goes back further, to the origin) and outside every gap the caller names (times the log was not
   written). Within an observed period a term nobody asked about counts 0; a period that is not observed is None
   for every term, never 0. The first period of a log usually starts before its first question, so it is left
   out. The first question cannot come before the log started, so this stretch never claims more than the log
   covers; for the simulated log a test checks it against the simulator's own window (`training.demand.sample`:
   SAMPLE_END back `days` days, with questions on every one of them). Inside the stretch, missing periods are never
   inferred from an absence of questions: times a real log was not written (outages, logging switched off) have
   to be named as `gaps`.
2. Forecast (`METHODS`). Five candidates, simplest first: the last period (naive, the baseline), the same period
   a week before (seasonal naive), the mean of the last 7 observed periods, simple exponential smoothing, and
   Holt's method with a damped trend; and, as a reference only, the mean of all observed periods (REFERENCE). The
   smoothing constants are fitted on the periods before the origin only (least squares of the one-step errors
   over a fixed grid). Forecasts are finite and never negative.
3. Evaluate (`backtest`). Rolling origin: for every term and every origin with at least MIN_DAYS observed periods
   before it, each method sees only the periods before the origin, forecasts the next 1 to 7, and the total of
   the next h periods is compared with what was then observed. Whether a term qualifies at an origin (MIN_DAYS
   observed periods, MIN_EVENTS questions) is decided from the periods before it as well. Targets that are not
   observed are skipped, not scored as 0. Errors: MAE and RMSE of the h-period totals, and the MAE relative to
   the naive method; no MAPE (most periods count 0).
4. Choose (`choose`). The candidate with the lowest mean relative MAE over the page's horizons (1, 3 and 7 days);
   a simpler candidate within PARSIMONY of it is taken instead. One method for every term, so a term's few
   periods never pick their own model. The mean of all observed periods (REFERENCE) is scored but is not a
   candidate: it cannot follow a change, and following a change is what a projection of interest is for. That is
   a product decision, made after the first backtest of the simulated log, in which the reference had the lower
   error at every horizon (the simulator keeps most topics at a constant rate). It is not an empirical result,
   and the backtest's output says so.
5. Uncertainty (`poisson_interval`). The count in the projected periods is taken as Poisson with the forecast as
   its mean: the equal-tailed interval of nominal coverage LEVEL. The periods of a window that are already
   observed are known and are added as they are; only the projected part is uncertain. The interval ignores the
   error of the forecast itself and assumes no bursts, so the backtest checks it on exactly the targets the page
   shows: each window (24 hours, 3 or 7 days) ending 1 to 7 days after the origin, projected part only. The page
   shows a kind's band only when, for every one of those targets, the intervals of the chosen method held the
   observed count at least LEVEL - COVERAGE_SLACK of the time over at least MIN_CASES cases. The method is chosen
   and its intervals are checked on the same log: there is no held-out data.
6. Page (`page_projection`). For each window of the page (24 hours, 3 or 7 days) and each of the next 7 days:
   the window's total as the chart counts it, made of the periods already observed plus the forecast for the
   rest, with its interval; and a label that compares this projected total with the latest observed total of
   the same window: rising when the latest total lies below the interval (the projection is higher), falling when
   it lies above, else stable; no label without a supported interval. A label is a projected change from the
   latest total, not a trend the method found: simple exponential smoothing projects a flat level, so the
   projected total moves only as observed periods leave the window. Terms that do not qualify get no projection.

The numbers describe the log they are computed from. On the made-up log of `training.demand sample` they are a
check of the method on simulated questions, not a measure of how well real demand can be predicted.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist

DAY = 86_400
MAX_H = 7                      # days projected
HORIZONS = (1, 3, 7)           # the page's choices, and the ones the method is chosen on
WINDOWS = (24, 72, 168)        # the page's windows, in hours: 24 hours, 3 days, 7 days
MIN_DAYS = 14                  # observed 24-hour periods a term needs before an origin
MIN_EVENTS = 10                # questions mentioning it in those periods
LEVEL = 0.8                    # the interval's nominal coverage
COVERAGE_SLACK = 0.05          # the backtest's coverage may fall this far below LEVEL
MIN_CASES = 30                 # backtest cases each horizon needs before coverage or errors are trusted
PARSIMONY = 0.02               # a simpler method this close to the best one is chosen instead
KINDS = {"keywords": 1, "areas": 2}   # position in a page row: [time, keywords, areas, posts]

LABELS = {
    "naive": "Naive (the last 24 hours again)",
    "seasonal_naive": "Seasonal naive (the same day a week before)",
    "mean": "Mean of all observed days",
    "moving_average": "Mean of the last 7 observed days",
    "ses": "Simple exponential smoothing",
    "holt_damped": "Holt's linear trend, damped",
}


# ---------- 1. counting ----------

def period_edges(origin: int, start: int, gaps=()) -> list[bool]:
    """Which 24-hour periods before `origin` are observed, oldest first. Period j counted back from the origin
    covers (origin - (j+1) DAY, origin - j DAY]; it is observed when it starts at or after `start` and no gap
    [g0, g1) (Unix seconds) overlaps it. Only whole periods after `start` are listed."""
    if origin < start:
        return []
    n = (origin - start) // DAY
    seen = []
    for j in range(n - 1, -1, -1):
        lo, hi = origin - (j + 1) * DAY, origin - j * DAY
        seen.append(not any(g0 < hi and g1 > lo for g0, g1 in gaps))
    return seen


def count_series(rows: list[list], origin: int, start: int, kind: str, gaps=()) -> dict[str, list[int | None]]:
    """Term -> questions per 24-hour period, oldest first, None for a period that is not observed. `rows` are the
    page's rows ([time, keywords, areas, posts]); a question that names a term twice counts once."""
    seen = period_edges(origin, start, gaps)
    n, idx = len(seen), KINDS[kind]
    out: dict[str, list[int | None]] = {}
    for row in rows:
        t = row[0]
        if t > origin or t <= origin - n * DAY:
            continue
        i = n - 1 - (origin - t) // DAY            # (origin - (j+1) DAY, origin - j DAY] -> period j -> index n-1-j
        if not seen[i]:
            continue
        for term in dict.fromkeys(row[idx]):
            out.setdefault(term, [0 if s else None for s in seen])[i] += 1
    return out


def qualifies(y: list[int | None]) -> str | None:
    """None when a series may be projected, else why not: "history" (fewer than MIN_DAYS observed periods),
    "zero" (nobody asked) or "sparse" (fewer than MIN_EVENTS questions)."""
    seen = [v for v in y if v is not None]
    if len(seen) < MIN_DAYS:
        return "history"
    total = sum(seen)
    return "zero" if total == 0 else "sparse" if total < MIN_EVENTS else None


# ---------- 2. methods: each takes the observed history (None = not observed) and returns h values and its fit ----------

def _seen(y):
    return [v for v in y if v is not None]


def naive(y, h):
    return [float(_seen(y)[-1])] * h, {}


def seasonal_naive(y, h, period=7):
    out = []
    for s in range(1, h + 1):
        i = len(y) + s - 1 - period * math.ceil(s / period)      # the same position one period (or more) back
        while i >= 0 and y[i] is None:
            i -= period
        out.append(float(y[i]) if i >= 0 else naive(y, 1)[0][0])
    return out, {"period": period}


def mean(y, h):
    seen = _seen(y)
    return [sum(seen) / len(seen)] * h, {"days": len(seen)}


def moving_average(y, h, window=7):
    seen = _seen(y)[-window:]
    return [sum(seen) / len(seen)] * h, {"window": window}


ALPHAS = tuple(round(0.05 * i, 2) for i in range(1, 20))     # 0.05 .. 0.95
BETAS = (0.05, 0.1, 0.2, 0.3)
PHI = 0.9


def _start(y):
    first = _seen(y)[:7]
    return sum(first) / len(first)


def _ses(y, alpha, level):
    sse = 0.0
    for v in y:
        if v is None:                    # not observed: the level carries over
            continue
        e = v - level
        sse += e * e
        level += alpha * e
    return level, sse


def ses(y, h):
    """Level only. The smoothing constant minimises the squared one-step errors over the history (ALPHAS; a tie
    goes to the smaller constant), the level starts at the mean of the first 7 observed periods."""
    l0 = _start(y)
    sse, alpha, level = min((s, a, lv) for a in ALPHAS for lv, s in [_ses(y, a, l0)])
    return [max(0.0, level)] * h, {"alpha": alpha}


def _holt(y, alpha, beta, level):
    slope, sse = 0.0, 0.0
    for v in y:
        f = level + PHI * slope
        if v is None:
            level, slope = f, PHI * slope
            continue
        e = v - f
        sse += e * e
        new = f + alpha * e
        slope = beta * (new - level) + (1 - beta) * PHI * slope
        level = new
    return level, slope, sse


def holt_damped(y, h):
    """Level and a trend that fades by PHI a day; both constants fitted like `ses` (ALPHAS x BETAS), the trend
    starts at 0."""
    l0 = _start(y)
    sse, alpha, beta, level, slope = min((s, a, b, lv, sl) for a in ALPHAS for b in BETAS
                                         for lv, sl, s in [_holt(y, a, b, l0)])
    out, damp = [], 0.0
    for s in range(1, h + 1):
        damp += PHI ** s
        out.append(max(0.0, level + damp * slope))
    return out, {"alpha": alpha, "beta": beta, "phi": PHI}


METHODS = {"naive": naive, "seasonal_naive": seasonal_naive, "mean": mean, "moving_average": moving_average,
           "ses": ses, "holt_damped": holt_damped}
# The methods the page may use, simplest first (the order `choose` prefers). The mean of all observed days is
# evaluated as a reference only: it is the best forecast when a topic's rate never changes, which is how the
# simulator draws most topics (on the simulated log it has the lowest error at every horizon), but it weighs a day
# four weeks ago like yesterday and so cannot follow a change at all, which is what a projection of interest is
# for. Leaving it out is a product decision, taken after the first backtest, not an empirical result.
CANDIDATES = ("naive", "seasonal_naive", "moving_average", "ses", "holt_damped")
REFERENCE = ("mean",)


def forecast(method: str, y: list[int | None], h: int = MAX_H) -> tuple[list[float], dict]:
    """The next `h` periods from the observed history `y` (oldest first) by one of METHODS: finite, never negative."""
    values, fit = METHODS[method](y, h)
    if len(values) != h or not all(math.isfinite(v) and v >= 0 for v in values):
        raise ValueError(f"{method} gave {values}")
    return values, fit


# ---------- 5. uncertainty ----------

def poisson_quantile(mu: float, p: float) -> int:
    """The smallest k with P(X <= k) >= p for X ~ Poisson(mu)."""
    if mu <= 0:
        return 0
    if mu > 600:                                                     # exp(-mu) underflows: normal approximation
        return max(0, math.ceil(mu + NormalDist().inv_cdf(p) * math.sqrt(mu) - 0.5))
    k, pmf = 0, math.exp(-mu)
    cdf = pmf
    while cdf < p and k < mu + 60 * math.sqrt(mu) + 60:
        k += 1
        pmf *= mu / k
        cdf += pmf
    return k


def poisson_interval(mu: float, level: float = LEVEL) -> tuple[int, int]:
    """Equal-tailed interval of a Poisson count: it holds the count with probability at least `level`."""
    return poisson_quantile(mu, (1 - level) / 2), poisson_quantile(mu, (1 + level) / 2)


# ---------- 3. evaluation ----------

def backtest(series: dict[str, dict[str, list[int | None]]], methods=tuple(METHODS), max_h: int = MAX_H) -> dict:
    """Rolling-origin evaluation over every term of every kind. For each origin t (the first t periods are the
    history) a method sees y[:t] only. Two sets of targets:
    - "metrics", for the errors: the total of y[t:t+h], h = 1..max_h; for "all" and for each kind, method ->
      horizon -> {"n", "mae", "rmse", "coverage"} (coverage: share of targets inside the Poisson interval);
    - "windows", for the intervals: what the page shows, each window of WINDOWS ending d = 1..max_h periods after
      the origin, its projected part only (the periods it still holds from before the origin are known); group ->
      method -> window (hours) -> d -> {"n", "coverage"}.
    Also the number of terms and origins that were evaluated."""
    acc: dict = {}
    cov: dict = {}
    terms = {k: set() for k in series}
    origins = 0
    for kind, by_term in series.items():
        for term in sorted(by_term):
            y = by_term[term]
            for t in range(MIN_DAYS, len(y)):
                history = y[:t]
                if qualifies(history) is not None:      # decided from the history only
                    continue
                fits = {m: forecast(m, history, max_h)[0] for m in methods}
                scored = False
                for h in range(1, max_h + 1):
                    target = y[t:t + h]
                    if len(target) < h:
                        break
                    if any(v is None for v in target):    # not observed: not a zero, so not scored
                        continue
                    actual = sum(target)
                    for m in methods:
                        pred = sum(fits[m][:h])
                        lo, hi = poisson_interval(pred)
                        for group in ("all", kind):
                            a = acc.setdefault(group, {}).setdefault(m, {}).setdefault(h, [0, 0.0, 0.0, 0])
                            a[0] += 1
                            a[1] += abs(pred - actual)
                            a[2] += (pred - actual) ** 2
                            a[3] += lo <= actual <= hi
                    scored = True
                for hours in WINDOWS:                     # the page's own targets, for its intervals
                    w = hours // 24
                    if len(history) < w or any(v is None for v in history[-w:]):
                        continue                          # the page shows no window whose latest total is unknown
                    for d in range(1, max_h + 1):
                        a = max(0, d - w)                 # periods a .. d-1 after the origin are projected
                        target = y[t + a:t + d]
                        if len(target) < d - a or any(v is None for v in target):
                            continue
                        actual = sum(target)
                        for m in methods:
                            lo, hi = poisson_interval(sum(fits[m][a:d]))
                            for group in ("all", kind):
                                c = cov.setdefault(group, {}).setdefault(m, {}).setdefault(hours, {}).setdefault(d, [0, 0])
                                c[0] += 1
                                c[1] += lo <= actual <= hi
                if scored:
                    terms[kind].add(term)
                    origins += 1
    out = {group: {m: {h: {"n": n, "mae": ae / n, "rmse": math.sqrt(se / n), "coverage": held / n}
                       for h, (n, ae, se, held) in hs.items()} for m, hs in ms.items()} for group, ms in acc.items()}
    windows = {group: {m: {hours: {d: {"n": n, "coverage": held / n} for d, (n, held) in ds.items()}
                           for hours, ds in ws.items()} for m, ws in ms.items()} for group, ms in cov.items()}
    return {"metrics": out, "windows": windows, "terms": {k: len(v) for k, v in terms.items()}, "term_origins": origins}


def relative(metrics: dict, method: str, h: int) -> float | None:
    """MAE of `method` over the MAE of the naive method at horizon h (pooled over terms and origins)."""
    try:
        base, mine = metrics["naive"][h], metrics[method][h]
    except KeyError:
        return None
    return mine["mae"] / base["mae"] if base["mae"] > 0 else None


def choose(metrics: dict, horizons=HORIZONS) -> tuple[str | None, dict]:
    """The candidate with the lowest mean relative MAE over `horizons`, or a simpler candidate within PARSIMONY of
    it; the scores include the reference methods, which are never chosen. None when a horizon has fewer than
    MIN_CASES cases: too little history to compare methods."""
    if not metrics or any(metrics.get("naive", {}).get(h, {}).get("n", 0) < MIN_CASES for h in horizons):
        return None, {}
    score = {}
    for m in METHODS:
        rel = [relative(metrics, m, h) for h in horizons]
        if m in metrics and all(r is not None for r in rel):
            score[m] = sum(rel) / len(rel)
    ranked = [m for m in CANDIDATES if m in score]
    if not ranked:
        return None, score
    best = min(score[m] for m in ranked)
    return next(m for m in ranked if score[m] <= best * (1 + PARSIMONY)), score


def intervals_hold(windows: dict, method: str, max_h: int = MAX_H) -> dict[int, bool]:
    """For each window of WINDOWS (hours): whether the method's nominal intervals held at least
    LEVEL - COVERAGE_SLACK of the backtest's targets at every day 1..max_h ahead, each over at least MIN_CASES
    cases. `windows` is one group of `backtest`'s "windows". The page shows a kind's band only when every window
    holds: one rule per kind."""
    ws = windows.get(method, {})
    return {hours: all(d in ws.get(hours, {}) and ws[hours][d]["n"] >= MIN_CASES
                       and ws[hours][d]["coverage"] >= LEVEL - COVERAGE_SLACK for d in range(1, max_h + 1))
            for hours in WINDOWS}


# ---------- 6. the page ----------

def project(y: list[int | None], values: list[float], with_intervals: bool) -> dict:
    """For each window (hours) the latest observed total and, for each of the next MAX_H days, the window's total
    then: [expected, low, high, label] with label 1 rising, -1 falling, 0 stable (low, high and label None without
    intervals). `values` is the forecast of the next MAX_H periods. The window ending d days after the origin holds
    the last (w - d) observed periods and the forecast for the d periods since (only forecasts once d >= w)."""
    out = {}
    for hours in WINDOWS:
        w = hours // 24
        last = y[-w:]
        if len(last) < w or any(v is None for v in last):
            continue
        latest = sum(last)
        points = []
        for d in range(1, MAX_H + 1):
            kept = sum(y[len(y) - (w - d):]) if d < w else 0
            future = sum(values[max(0, d - w):d])
            point = [round(kept + future, 2), None, None, None]
            if with_intervals:
                lo, hi = poisson_interval(future)
                point[1:] = [kept + lo, kept + hi, 1 if latest < kept + lo else -1 if latest > kept + hi else 0]
            points.append(point)
        out[str(hours)] = {"last": latest, "p": points}
    return out


def _r(x, nd=3):
    return None if x is None else round(x, nd)


def evaluate(rows: list[list], origin: int, start: int, gaps=()) -> tuple[dict, dict, str | None, dict]:
    """Count, backtest and choose: (series by kind, backtest result, chosen method or None, scores)."""
    series = {kind: count_series(rows, origin, start, kind, gaps) for kind in KINDS}
    result = backtest(series)
    method, score = choose(result["metrics"].get("all", {}))
    return series, result, method, score


def page_projection(rows: list[list], origin: int, start: int, sample: bool, gaps=()) -> dict:
    """What the page needs to draw the projection: the method chosen on this log's backtest, whether its intervals
    hold, the observed stretch, and per keyword and area that qualifies the numbers of `project` and the fitted
    constants. Without enough history for the backtest, a "status" saying so and no projection."""
    seen = period_edges(origin, start, gaps)
    base = {"origin": origin, "from": origin - len(seen) * DAY, "periods": len(seen), "observed": sum(seen),
            "sample": bool(sample), "horizons": list(HORIZONS), "level": LEVEL,
            "min_coverage": round(LEVEL - COVERAGE_SLACK, 3), "min_days": MIN_DAYS, "min_events": MIN_EVENTS}
    series, result, method, score = evaluate(rows, origin, start, gaps)
    if method is None:
        return {**base, "status": "insufficient",
                "reason": f"Too little history to compare methods: fewer than {MIN_CASES} backtest cases at a "
                          f"horizon (terms need {MIN_DAYS} observed days and {MIN_EVENTS} questions before an origin)."}
    metrics, windows = result["metrics"], result["windows"]
    held = {kind: intervals_hold(windows.get(kind, {}), method) for kind in KINDS}
    out = {**base, "status": "ok", "method": method, "label": LABELS[method],
           "intervals": {kind: all(h.values()) for kind, h in held.items()},
           "backtest": {"cases": {g: [metrics.get(g, {}).get("naive", {}).get(h, {}).get("n", 0) for h in HORIZONS]
                                  for g in ("all", *KINDS)},
                        "terms": result["terms"],
                        "score": {m: _r(s) for m, s in score.items()},
                        "mae": {m: [_r(metrics["all"][m][h]["mae"], 2) for h in HORIZONS] for m in score},
                        # the interval's coverage for each window the page shows, 1..MAX_H days ahead, and whether
                        # that window held (the band needs every window of its kind)
                        "coverage": {k: {str(hours): [_r(windows.get(k, {}).get(method, {}).get(hours, {}).get(d, {})
                                                         .get("coverage")) for d in range(1, MAX_H + 1)]
                                         for hours in WINDOWS} for k in KINDS},
                        "held": {k: {str(hours): ok for hours, ok in h.items()} for k, h in held.items()}}}
    for kind, by_term in series.items():
        out[kind] = {}
        for term, y in sorted(by_term.items()):
            if qualifies(y) is not None:
                continue
            values, fit = forecast(method, y)
            out[kind][term] = {"n": sum(v for v in y if v is not None), "fit": fit,
                               "w": project(y, values, out["intervals"][kind])}
    return out


# ---------- command line ----------

_SPAN = {24: "24-hour window", 72: "3-day window", 168: "7-day window"}


def _table(result: dict, method: str | None, score: dict) -> str:
    lines = []
    for group in ("all", *KINDS):
        ms = result["metrics"].get(group)
        if not ms:
            lines.append(f"{group}: no backtest cases")
            continue
        n = {h: ms["naive"][h]["n"] for h in HORIZONS if h in ms["naive"]}
        lines.append(f"{group}: cases per horizon " + ", ".join(f"{h} d: {c}" for h, c in n.items())
                     + (f"; terms {result['terms'][group]}" if group in result["terms"] else ""))
        lines.append(f"  {'method':16s}" + "".join(f"   MAE {h}d  RMSE {h}d  rel {h}d" for h in HORIZONS))
        for m in METHODS:
            if m not in ms:
                continue
            cells = []
            for h in HORIZONS:
                x = ms[m].get(h)
                r = relative(ms, m, h)
                cells.append(f"  {x['mae']:7.3f} {x['rmse']:7.3f} {r:6.3f}" if x and r is not None else "  " + "-" * 22)
            note = "   <- chosen" if m == method else "   (reference, never chosen)" if m in REFERENCE else ""
            lines.append(f"  {m:16s}" + "".join(cells) + (note if group == "all" else ""))
        wins = result.get("windows", {}).get(group, {})
        if method and method in wins:
            lines.append(f"  nominal {LEVEL:.0%} Poisson interval of {method}: coverage of the projected part of each "
                         f"window the page shows, 1..{MAX_H} d ahead (cases)")
            held = intervals_hold(wins, method)
            for hours in WINDOWS:
                ds = wins[method].get(hours, {})
                lines.append(f"    {_SPAN[hours]:15s}" + " ".join(f"{ds[d]['coverage']:.3f}({ds[d]['n']})" if d in ds
                                                             else "-" for d in range(1, MAX_H + 1))
                             + ("" if held[hours] else f"   below {LEVEL - COVERAGE_SLACK:.2f}"))
            if group in KINDS:
                lines.append(f"    -> band {'shown' if all(held.values()) else 'not shown'} for {group} (needs "
                             f">= {LEVEL - COVERAGE_SLACK:.2f} in every window at every day, over >= {MIN_CASES} cases)")
        lines.append("")
    if method:
        lines.append(f"mean relative MAE over {', '.join(f'{h} d' for h in HORIZONS)} (lower is better): "
                     + ", ".join(f"{m} {s:.3f}" for m, s in score.items()))
        everyone = result["metrics"]["all"]
        for ref in REFERENCE:
            lower = [h for h in HORIZONS if ref in everyone and everyone[ref][h]["mae"] < everyone[method][h]["mae"]]
            if lower:
                lines.append(f"lower error than {method}: {ref} ({LABELS[ref]}), a reference, at "
                             + ("every horizon" if len(lower) == len(HORIZONS) else ", ".join(f"{h} d" for h in lower))
                             + " (MAE " + " / ".join(f"{everyone[ref][h]['mae']:.3f}" for h in HORIZONS) + " against "
                             + " / ".join(f"{everyone[method][h]['mae']:.3f}" for h in HORIZONS) + ")")
        lines.append(f"chosen: {method} ({LABELS[method]}): the lowest score among the candidates {', '.join(CANDIDATES)}"
                     f" (a simpler candidate within {PARSIMONY:.0%} of the best would be preferred)")
        lines.append(f"{', '.join(REFERENCE)} is a reference, not a candidate: it cannot follow a change. That is a product "
                     "decision, made after the first backtest of the simulated log, not an empirical result.")
    else:
        lines.append(f"no method chosen: fewer than {MIN_CASES} cases at a horizon (too little history)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from .demand import page_data, read_entries        # the page's own rows, origin and observed stretch

    p = argparse.ArgumentParser(prog="python -m training.forecast", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backtest", help="compare the methods on a log, as the page would")
    b.add_argument("log", type=Path)
    b.add_argument("--json", action="store_true", help="print the projection's metadata as JSON")
    args = p.parse_args(argv)
    data = page_data(read_entries(args.log), projection=True)
    proj = data.get("projection")
    if not proj:
        print(f"no /ask entries in {args.log}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({k: v for k, v in proj.items() if k not in KINDS}, indent=2))
        return 0
    series, result, method, score = evaluate(data["rows"], proj["origin"], proj["from"])
    origin = datetime.fromtimestamp(proj["origin"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    first = datetime.fromtimestamp(proj["from"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print(("SIMULATED questions (training.demand sample): this is a backtest on simulated data, "
           "not evidence of real-world accuracy\n" if proj["sample"] else "")
          + "the same log is used to choose the method and to check its intervals: there is no held-out data\n"
          + f"forecast origin {origin} (the last question); {proj['observed']} observed 24-hour periods from {first}")
    print(f"terms that qualify now (>= {MIN_DAYS} observed days, >= {MIN_EVENTS} questions): "
          + ", ".join(f"{k} {sum(1 for y in s.values() if qualifies(y) is None)} of {len(s)}" for k, s in series.items()))
    print()
    print(_table(result, method, score))
    return 0


if __name__ == "__main__":
    sys.exit(main())
