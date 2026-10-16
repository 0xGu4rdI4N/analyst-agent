"""Command line entry point: python -m analyst_agent.cli "question" """
from __future__ import annotations

import argparse
import json
import os

from .agents import AnalystAgent
from .llm import DEFAULT_MODEL, OllamaLLM
from .warehouse import build_warehouse

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "warehouse.db")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Ask the warehouse a business question.")
    p.add_argument("question", nargs="?")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--build", action="store_true", help="(re)build the synthetic warehouse and exit")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = p.parse_args(argv)

    if args.build or not os.path.exists(args.db):
        os.makedirs(os.path.dirname(args.db), exist_ok=True)
        build_warehouse(args.db)
        print(f"warehouse built at {args.db}")
        if args.build:
            return 0
    if not args.question:
        p.error("a question is required")

    out = AnalystAgent(OllamaLLM(args.model), args.db).ask(args.question)
    if args.json:
        print(json.dumps(out.to_dict(), indent=2, default=str))
        return 0
    print(f"\n{out.headline}\n{out.insight}\n")
    print(" | ".join(out.columns))
    for row in out.rows[:20]:
        print(" | ".join(str(v) for v in row))
    print(f"\nSQL ({len(out.attempts)} attempt(s), {'verified' if out.verified else 'UNVERIFIED'}):\n{out.sql}")
    for c in out.caveats:
        print(f"! {c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
