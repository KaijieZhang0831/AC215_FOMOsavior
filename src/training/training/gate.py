"""Promotion gate: may a challenger answer model replace the champion (the deployed one)?

    python -m training.gate --champion run1/deployed.json --challenger run1/tuned.json \
                            --champion run2/deployed.json --challenger run2/tuned.json [--lenient]

Each --champion/--challenger pair is one paired run: both reports come from `agent evaluate` on the same test
split in the same pipeline run, so they share the planner, the data version and the judge. The bar is fixed
here, before any result is looked at (benchmark/evaluation/promotion_gate.md says why each number):

  1. better answers   rubric coverage, paired over the items both answered: 95% CI lower bound of the
                      difference (challenger - champion) > 0
  2. no worse         behaviour accuracy, paired over all valid items of all runs together: one-sided 95%
     behaviour        lower bound of the difference > -0.05 (non-inferiority, margin 5 points). Pooled, because
                      planner noise makes one run of 85 items too small for this margin
  3. no more red      share of answers with at least one red flag, same items as 1: challenger <= champion
     flags
  4. valid run        agent errors + judge failures < 5% of the items, in each report; otherwise the run
                      does not count and is rerun
  5. replicated       criteria 1, 3 and 4 hold in each of at least 2 paired runs (2 is pooled over them)

The challenger is promoted only if every criterion holds. Confidence bounds come from a paired bootstrap
(10,000 resamples, fixed seed), so the same reports always give the same decision.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

ANSWERING = ("answer", "partial")


@dataclass
class Bar:
    behaviour_margin: float = 0.05   # criterion 2: largest acceptable drop in behaviour accuracy
    max_invalid: float = 0.05        # criterion 4: agent errors + judge failures, share of items
    min_runs: int = 2                # criterion 5
    reps: int = 10_000               # bootstrap resamples
    seed: int = 0


@dataclass
class RunResult:
    name: str
    n_paired: int
    n_answered: int
    coverage_diff: float | None
    coverage_ci: tuple[float, float] | None
    behaviour_diff: float
    behaviour_lower: float
    red_flags: tuple[float, float] | None          # (champion share, challenger share)
    invalid: tuple[float, float]                   # (champion share, challenger share)
    checks: dict[str, bool] = field(default_factory=dict)
    behaviour_diffs: list[int] = field(default_factory=list, repr=False)   # per item, for pooling

    @property
    def passed(self) -> bool:
        return all(self.checks.values())


def load(path: str | Path) -> dict[str, dict]:
    return {it["id"]: it for it in json.loads(Path(path).read_text())["items"]}


def failed(it: dict) -> bool:
    """An agent error or a failed judge call: the item says nothing about the model."""
    return bool(it.get("error")) or it.get("got") == "error" or bool((it.get("judge") or {}).get("error"))


def correct(it: dict, lenient: bool = False) -> bool:
    key = "result_lenient" if lenient and "result_lenient" in it else "result"
    return it.get(key) == "correct"


def judged(it: dict) -> bool:
    return it.get("got") in ANSWERING and (it.get("judge") or {}).get("coverage") is not None


def bootstrap_means(diffs: list[float], reps: int, seed: int) -> list[float]:
    rng = random.Random(seed)
    n = len(diffs)
    return sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))


def invalid_share(items: dict[str, dict]) -> float:
    return sum(failed(it) for it in items.values()) / len(items) if items else 1.0


def compare(champion: dict[str, dict], challenger: dict[str, dict], bar: Bar = Bar(), name: str = "run",
            lenient: bool = False) -> RunResult:
    """Criteria 1, 3 and 4 for one paired run; behaviour (2) is measured here and decided over all runs."""
    ids = sorted(i for i in set(champion) & set(challenger) if not failed(champion[i]) and not failed(challenger[i]))
    beh = [correct(challenger[i], lenient) - correct(champion[i], lenient) for i in ids]
    beh_means = bootstrap_means(beh, bar.reps, bar.seed) if beh else [0.0]
    beh_lower = beh_means[int(0.05 * len(beh_means))]               # one-sided 95%

    both = [i for i in ids if judged(champion[i]) and judged(challenger[i])]
    cov_diff = cov_ci = red = None
    if both:
        d = [challenger[i]["judge"]["coverage"] - champion[i]["judge"]["coverage"] for i in both]
        means = bootstrap_means(d, bar.reps, bar.seed)
        cov_diff, cov_ci = sum(d) / len(d), (means[int(0.025 * bar.reps)], means[int(0.975 * bar.reps)])
        flag = lambda it: (it["judge"].get("red_flags_hit") or 0) > 0   # noqa: E731
        red = (sum(flag(champion[i]) for i in both) / len(both), sum(flag(challenger[i]) for i in both) / len(both))

    inv = (invalid_share(champion), invalid_share(challenger))
    checks = {
        "1 better answers": cov_ci is not None and cov_ci[0] > 0,
        "3 red flags not higher": red is not None and red[1] <= red[0],
        "4 valid run": max(inv) < bar.max_invalid,
    }
    return RunResult(name, len(ids), len(both), cov_diff, cov_ci, sum(beh) / len(beh) if beh else 0.0,
                     beh_lower, red, inv, checks, beh)


def pooled_behaviour(runs: list[RunResult], bar: Bar = Bar()) -> tuple[float, float, int]:
    """Criterion 2: the behaviour difference over the paired items of all runs together (mean, one-sided 95%
    lower bound, items)."""
    diffs = [d for r in runs for d in r.behaviour_diffs]
    if not diffs:
        return 0.0, float("-inf"), 0
    means = bootstrap_means(diffs, bar.reps, bar.seed)
    return sum(diffs) / len(diffs), means[int(0.05 * len(means))], len(diffs)


def decide(runs: list[RunResult], bar: Bar = Bar()) -> tuple[bool, dict[str, bool]]:
    """Criteria 1, 3, 4 in every run, 2 over all runs pooled, and 5: enough runs."""
    _, lower, n = pooled_behaviour(runs, bar)
    overall = {
        "1, 3, 4 hold in every run": bool(runs) and all(r.passed for r in runs),
        "2 behaviour not worse (pooled)": n > 0 and lower > -bar.behaviour_margin,
        f"5 replicated (at least {bar.min_runs} runs)": len(runs) >= bar.min_runs,
    }
    return all(overall.values()), overall


def report(runs: list[RunResult], bar: Bar = Bar()) -> str:
    promote, overall = decide(runs, bar)
    mark = lambda ok: "pass" if ok else "**fail**"   # noqa: E731
    lines = ["| criterion | " + " | ".join(r.name for r in runs) + " |",
             "|---|" + "---|" * len(runs)]
    for key in runs[0].checks:
        lines.append(f"| {key} | " + " | ".join(mark(r.checks[key]) for r in runs) + " |")
    lines += ["", "| measure | " + " | ".join(r.name for r in runs) + " |", "|---|" + "---|" * len(runs)]

    def cell(r: RunResult, what: str) -> str:
        if what == "items":
            return f"{r.n_paired} paired, {r.n_answered} both answered"
        if what == "coverage":
            return "-" if r.coverage_ci is None else (
                f"{r.coverage_diff:+.3f} [{r.coverage_ci[0]:+.3f}, {r.coverage_ci[1]:+.3f}]")
        if what == "behaviour":
            return f"{r.behaviour_diff:+.3f} (this run's lower bound {r.behaviour_lower:+.3f})"
        if what == "red":
            return "-" if r.red_flags is None else f"{r.red_flags[0]:.0%} -> {r.red_flags[1]:.0%}"
        return f"{r.invalid[0]:.0%} / {r.invalid[1]:.0%}"

    for label, what in [("items", "items"), ("coverage diff [95% CI]", "coverage"),
                        ("behaviour accuracy diff", "behaviour"), ("answers with a red flag", "red"),
                        ("invalid items (champion / challenger)", "invalid")]:
        lines.append(f"| {label} | " + " | ".join(cell(r, what) for r in runs) + " |")
    mean, lower, n = pooled_behaviour(runs, bar)
    lines += ["", f"Behaviour, pooled over {len(runs)} run(s), {n} paired items: {mean:+.3f}, one-sided 95% lower "
              f"bound {lower:+.3f} (must be above {-bar.behaviour_margin:+.2f}).",
              "", *[f"- {k}: {mark(v)}" for k, v in overall.items()], "",
              f"**Decision: {'promote the challenger' if promote else 'keep the champion'}.**"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m training.gate", description=__doc__.split("\n\n")[0])
    p.add_argument("--champion", action="append", required=True, help="report of the deployed model (repeat per run)")
    p.add_argument("--challenger", action="append", required=True, help="report of the candidate (same order)")
    p.add_argument("--name", action="append", help="a label per run (default run1, run2, ...)")
    p.add_argument("--lenient", action="store_true", help="behaviour by result_lenient where the reports have it")
    p.add_argument("--out", help="also write the table to this Markdown file")
    args = p.parse_args(argv)
    if len(args.champion) != len(args.challenger):
        p.error("give one --challenger per --champion")
    names = args.name or [f"run{i + 1}" for i in range(len(args.champion))]
    runs = [compare(load(a), load(b), name=n, lenient=args.lenient)
            for a, b, n in zip(args.champion, args.challenger, names)]
    text = report(runs)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")
    return 0 if decide(runs)[0] else 1


if __name__ == "__main__":
    sys.exit(main())
