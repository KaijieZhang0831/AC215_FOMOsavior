"""Agent CLI.

  python -m agent ask "Which Rust database projects gained the most stars in the past 30 days?"
  python -m agent evaluate [--fill-expected [--overwrite]] [--agent baseline|gold]
"""
from __future__ import annotations

import argparse
import sys

from . import evaluate, sqlguard
from .baseline import answer


def cmd_ask(args) -> int:
    con = sqlguard.connect_readonly()
    a = answer(args.question, con)
    print(f"behavior: {a.behavior}")
    if a.message:
        print(f"message:  {a.message}")
    if a.sql:
        print(f"sql:\n  {a.sql}")
    if a.error:
        print(f"error:    {a.error}")
    if a.columns:
        print(" | ".join(a.columns))
        for r in a.rows[:20]:
            print(" | ".join(str(v) for v in r))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.set_defaults(fn=cmd_ask)
    e = sub.add_parser("evaluate")
    e.add_argument("--fill-expected", action="store_true")
    e.add_argument("--overwrite", action="store_true")
    e.add_argument("--agent", choices=["baseline", "gold"], default="baseline")
    e.set_defaults(fn=evaluate.main)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
