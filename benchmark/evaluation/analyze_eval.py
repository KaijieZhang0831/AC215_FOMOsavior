"""Compare answer models on the MS3 test split from `agent evaluate` reports.

    python benchmark/evaluation/analyze_eval.py benchmark/evaluation/report_deployed.json \
        benchmark/evaluation/report_base.json [report_tuned.json] > benchmark/evaluation/analysis.md

Each report is one pipeline `evaluate` step (same planner, different answer model). Items where the agent
or the judge failed in ANY run are dropped from every run, so the comparison is paired on the same items.
Audit corrections (benchmark/audit/README.md): kcc_252 and kcc_265 are scored against `partial`.
"""
from __future__ import annotations

import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

ANSWERING = ("answer", "partial")
RELABEL = {"kcc_252": "partial", "kcc_265": "partial"}          # audit: wrong expected behaviour
AUDIT_FIX = {"kcc_018", "kcc_098", "kcc_128", "kcc_158", "kcc_219", "kcc_252", "kcc_265", "kcc_318"}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, c - h), min(1.0, c + h)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for b, c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def boot_ci(diffs: list[float], reps: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps)]


def failed(it: dict) -> bool:
    return bool(it.get("error")) or bool((it.get("judge") or {}).get("error"))


def strict_ok(it: dict) -> bool:
    return it["got"] == RELABEL.get(it["id"], it["expected"])


def lenient_ok(it: dict) -> bool:
    exp = RELABEL.get(it["id"], it["expected"])
    return strict_ok(it) or (exp == "clarify" and it["got"] in ANSWERING and bool((it.get("definition") or "").strip()))


def pct(k, n):
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {k / n:.0%} [{lo:.0%}, {hi:.0%}]"


def main(paths: list[str]) -> None:
    runs, stopped = {}, {}
    for p in paths:
        r = json.loads(Path(p).read_text())
        name = Path(p).stem.removeprefix("report_")
        runs[name] = {it["id"]: it for it in r["items"]}
        if r.get("stopped"):   # agent evaluate stopped early: this report holds only the questions scored before
            stopped[name] = r["stopped"]
    names = list(runs)
    ids_all = sorted(set.intersection(*(set(v) for v in runs.values())))
    dropped = sorted(i for i in ids_all if any(failed(runs[n][i]) for n in names))
    ids = [i for i in ids_all if i not in dropped]
    exp = {i: RELABEL.get(i, runs[names[0]][i]["expected"]) for i in ids}

    print("# MS3 answer-model comparison\n")
    for n in names:
        errs = sum(failed(runs[n][i]) for i in ids_all)
        print(f"- `{n}`: {len(ids_all)} items, {errs} with an agent or judge failure")
    for n, s in stopped.items():
        print(f"- **`{n}` is not a full evaluation**: the run stopped early ({s['reason']}, at the {s['step']} call) "
              f"after scoring {s['completed']} questions; the {len(s['not_run'])} it did not run are in no run's "
              f"paired set below.")
    print(f"\nPaired set: **{len(ids)} items** that ran cleanly in every run "
          f"({len(dropped)} dropped: {', '.join(dropped)}).")
    print(f"Expected behaviour in the paired set: {dict(Counter(exp.values()))}. "
          f"Audit relabels applied: {', '.join(k for k in RELABEL if k in ids)}.\n")

    # 1. behaviour accuracy
    print("## 1. Behaviour accuracy (95% Wilson CI)\n")
    print("| run | strict | lenient (stated definition accepted on clarify) |")
    print("|---|---|---|")
    for n in names:
        s = sum(strict_ok(runs[n][i]) for i in ids)
        l = sum(lenient_ok(runs[n][i]) for i in ids)
        print(f"| {n} | {pct(s, len(ids))} | {pct(l, len(ids))} |")
    if len(names) >= 2:
        a, b = names[0], names[1]
        b_ = sum(strict_ok(runs[a][i]) and not strict_ok(runs[b][i]) for i in ids)
        c_ = sum(strict_ok(runs[b][i]) and not strict_ok(runs[a][i]) for i in ids)
        same = sum(runs[a][i]["got"] == runs[b][i]["got"] for i in ids)
        print(f"\nPaired {a} vs {b}: {b_} items right only in {a}, {c_} only in {b}; "
              f"exact McNemar p = {mcnemar_exact(b_, c_):.2f}.")
        print(f"The behaviour is chosen by the planner, which is the same model in every run; the answer model "
              f"cannot change it. The two runs chose the same behaviour on {same}/{len(ids)} items "
              f"({same / len(ids):.0%}), so differences in this table are **planner run-to-run noise**, "
              f"not an answer-model effect.\n")

    # 2. behaviour confusion
    print("## 2. Where the behaviour goes wrong (first run, paired set)\n")
    n0 = names[0]
    conf = Counter((exp[i], runs[n0][i]["got"]) for i in ids)
    beh = ["answer", "partial", "clarify", "refuse"]
    print("| expected \\ got | " + " | ".join(beh) + " |")
    print("|---|" + "---|" * len(beh))
    for e in beh:
        print(f"| {e} | " + " | ".join(str(conf.get((e, g), 0)) for g in beh) + " |")
    over = [i for i in ids if exp[i] in ANSWERING and runs[n0][i]["got"] == "refuse"]
    n_ans = sum(exp[i] in ANSWERING for i in ids)
    print(f"\n**Over-refusal:** {pct(len(over), n_ans)} of answerable items (answer/partial) were refused "
          f"by `{n0}`.")
    for n in names[1:]:
        o2 = [i for i in ids if exp[i] in ANSWERING and runs[n][i]["got"] == "refuse"]
        print(f"`{n}`: {pct(len(o2), n_ans)}.")
    cats = Counter(runs[n0][i]["category"] for i in over)
    print(f"\nBy category: {dict(cats.most_common())}.\n")

    # 3. answer quality where both runs answered
    print("## 3. Answer quality (LLM judge), items every run answered\n")
    both = [i for i in ids if all(runs[n][i]["got"] in ANSWERING for n in names)
            and all((runs[n][i].get("judge") or {}).get("coverage") is not None for n in names)]
    print(f"{len(both)} items. Coverage = share of `must_address` points the judge marks as addressed; "
          f"red flags = `red_flags` items the answer commits.\n")
    print("| run | mean coverage | items with ≥1 red flag |")
    print("|---|---|---|")
    for n in names:
        cov = [runs[n][i]["judge"]["coverage"] for i in both]
        rf = sum(runs[n][i]["judge"].get("red_flags_hit", 0) > 0 for i in both)
        print(f"| {n} | {sum(cov) / len(cov):.2f} | {pct(rf, len(both))} |")
    if len(names) >= 2 and both:
        a, b = names[0], names[1]
        d = [runs[b][i]["judge"]["coverage"] - runs[a][i]["judge"]["coverage"] for i in both]
        lo, hi = boot_ci(d)
        print(f"\nPaired difference {b} − {a}: {sum(d) / len(d):+.3f} (bootstrap 95% CI [{lo:+.3f}, {hi:+.3f}]).")
        wins = sum(x > 0 for x in d); losses = sum(x < 0 for x in d)
        print(f"{b} better on {wins}, worse on {losses}, tied on {len(d) - wins - losses} items.")
        sub = [i for i in both if i not in AUDIT_FIX]
        if sub:
            d2 = [runs[b][i]["judge"]["coverage"] - runs[a][i]["judge"]["coverage"] for i in sub]
            lo2, hi2 = boot_ci(d2)
            print(f"Excluding the 8 audit-flagged items ({len(sub)} left): {sum(d2) / len(d2):+.3f} "
                  f"[{lo2:+.3f}, {hi2:+.3f}].")
    print()

    # 4. end-to-end score
    print("## 4. End-to-end: right behaviour and judged answer\n")
    print("Per item: 0 if the behaviour is wrong; else the judge's coverage "
          "(1.0 for a correct clarify/refuse with no must-address points).\n")
    print("| run | mean end-to-end score (all paired items) | answer+partial items only |")
    print("|---|---|---|")
    for n in names:
        def e2e(i):
            it = runs[n][i]
            if not strict_ok(it):
                return 0.0
            c = (it.get("judge") or {}).get("coverage")
            return 1.0 if c is None else c
        allv = [e2e(i) for i in ids]
        ans = [e2e(i) for i in ids if exp[i] in ANSWERING]
        print(f"| {n} | {sum(allv) / len(allv):.2f} | {sum(ans) / len(ans):.2f} (n={len(ans)}) |")
    print()


if __name__ == "__main__":
    main(sys.argv[1:])
