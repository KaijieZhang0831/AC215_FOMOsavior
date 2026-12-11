"""Caps on the model calls of benchmark runs (`agent evaluate`, and `training evaluate` through it).

A benchmark run sends a few hundred model calls in a row. Three limits keep that bounded. Each has a
default for a real model, can be changed in the environment, and 0 turns it off:

  per run   --max-llm-calls N    FOMO_EVAL_MAX_CALLS        300   the run stops after N calls
  pacing    --min-interval S     FOMO_EVAL_MIN_INTERVAL_S   5     at least S seconds between two calls
  per day                        FOMO_EVAL_DAILY_CALLS      300   all runs of one day (UTC) from this checkout

A run that reaches a cap stops through the circuit breaker (circuit.py): it keeps what it scored, the
report says "call_budget", and the command exits with EXIT_MODEL_FAILURE. A run that would start with
the day's budget used up sends nothing. With FOMO_LLM=fake none of this applies: no model is called.

The day's count is kept in a small JSON file next to the run reports (FOMO_EVAL_LEDGER, default
benchmark/results/.llm_calls, git-ignored and shared with `docker compose run agent evaluate` through the
benchmark volume), per provider and cloud project. It covers the runs started from one checkout, not
those of the whole team or of a pipeline's containers; those are bounded by the per-run cap.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_MAX_CALLS = 300
DEFAULT_MIN_INTERVAL_S = 5.0
DEFAULT_DAILY_CALLS = 300
KEEP_DAYS = 7   # days of counts kept in the ledger file


def _number(name: str, default: float, cast=float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number (0 turns the limit off), not {raw!r}") from None
    if value < 0:
        raise ValueError(f"{name} must not be negative, got {raw!r}")
    return value


LEDGER_NAME = ".llm_calls"                # in the folder of the run reports (evaluate.RESULTS)
RESULTS = Path("benchmark/results")        # relative to the repo root, where `agent evaluate` runs


def ledger_path(results: Path | None = None) -> Path:
    return Path(os.environ.get("FOMO_EVAL_LEDGER") or (results or RESULTS) / LEDGER_NAME)


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class Ledger:
    """Model calls per day and account: {"2026-12-11": {"vertex:my-project": 251}}."""

    def __init__(self, path: Path | None = None):
        self.path = path or ledger_path()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):   # no file yet, or one that cannot be read: start counting again
            return {}
        return data if isinstance(data, dict) else {}

    def used(self, account: str, day: str | None = None) -> int:
        count = (self._read().get(day or today()) or {}).get(account, 0)
        return count if isinstance(count, int) else 0

    def add(self, account: str, calls: int, day: str | None = None) -> int:
        """Add `calls` to the day's count and return the new count."""
        day = day or today()
        data = self._read()
        counts = data.get(day) if isinstance(data.get(day), dict) else {}
        counts[account] = self.used(account, day) + calls
        data[day] = counts
        data = {d: data[d] for d in sorted(data)[-KEEP_DAYS:]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return counts[account]


def account(provider: str) -> str:
    """What a day's budget is counted for: the provider and, on Vertex AI, the cloud project."""
    return f"{provider}:{os.environ.get('GCP_PROJECT', '') if provider == 'vertex' else ''}".rstrip(":")


@dataclass
class RunLimits:
    """The limits of one benchmark run, worked out before it starts."""
    account: str
    max_calls: int | None       # what the circuit breaker gets: the smaller of the run cap and what is left today
    min_interval_s: float
    run_cap: int                # 0 = off
    daily_cap: int              # 0 = off
    used_today: int             # before this run
    ledger: Ledger | None

    @classmethod
    def for_run(cls, provider: str, max_calls: int | None = None, min_interval_s: float | None = None,
                results: Path | None = None) -> RunLimits:
        """`max_calls` and `min_interval_s` are the command's flags; None means the environment or the default.
        `results` is the folder of the run reports, where the day's count is kept."""
        if provider == "fake":
            return cls(provider, max_calls, min_interval_s or 0.0, max_calls or 0, 0, 0, None)
        run_cap = max_calls if max_calls is not None else int(_number("FOMO_EVAL_MAX_CALLS", DEFAULT_MAX_CALLS, int))
        interval = min_interval_s if min_interval_s is not None else _number("FOMO_EVAL_MIN_INTERVAL_S", DEFAULT_MIN_INTERVAL_S)
        daily_cap = int(_number("FOMO_EVAL_DAILY_CALLS", DEFAULT_DAILY_CALLS, int))
        who, ledger = account(provider), Ledger(ledger_path(results))
        used = ledger.used(who) if daily_cap else 0
        if not daily_cap:
            effective = run_cap or None
        else:
            left = max(0, daily_cap - used)
            effective = min(run_cap, left) if run_cap else left
        return cls(who, effective, interval, run_cap, daily_cap, used, ledger if daily_cap else None)

    @property
    def exhausted(self) -> bool:
        """The day's budget is used up: the run must not start."""
        return bool(self.daily_cap) and self.used_today >= self.daily_cap

    @property
    def capped_by_day(self) -> bool:
        """What is left of the day's budget is the limit of this run, not the per-run cap."""
        left = self.daily_cap - self.used_today
        return bool(self.daily_cap) and (not self.run_cap or left < self.run_cap)

    def record(self, calls: int) -> None:
        if self.ledger is not None and calls:
            self.ledger.add(self.account, calls)

    def describe(self) -> str:
        if self.ledger is None and not self.max_calls and not self.min_interval_s:
            return "model call limits: none"
        run = f"{self.run_cap} per run" if self.run_cap else "no cap per run"
        pace = f"{self.min_interval_s:g} s between calls" if self.min_interval_s else "no pause between calls"
        day = (f"{self.daily_cap} per day for {self.account} ({self.used_today} used before this run)"
               if self.daily_cap else "no cap per day")
        return f"model call limits: {run}, {pace}, {day}"

    def as_dict(self, sent: int) -> dict:
        return {"max_llm_calls": self.run_cap or None, "min_interval_s": self.min_interval_s,
                "daily_calls": self.daily_cap or None, "account": self.account,
                "used_today_before": self.used_today, "used_today_after": self.used_today + sent}
