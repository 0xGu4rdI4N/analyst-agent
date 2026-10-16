"""Execution-accuracy evaluation with a failure-mode breakdown.

    python -m evals.run_eval --dry-run          # harness check: scores the gold SQL against itself
    python -m evals.run_eval --limit 20         # live run against the local Ollama model
    python -m evals.run_eval --no-critic        # ablation: planner + executor only

A prediction is correct when its result set matches the gold result set
(order-insensitive unless the gold query orders and limits, column names ignored).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Sequence

from analyst_agent.agents import AnalystAgent
from analyst_agent.llm import DEFAULT_MODEL, OllamaLLM
from analyst_agent.sql_guard import SQLRejected, run_query
from analyst_agent.warehouse import build_warehouse

from .benchmark import build_benchmark

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL_DB = os.path.join(ROOT, "data", "eval_warehouse.db")


def _norm(v):
    return round(v, 2) if isinstance(v, float) else v


def _rows(rows: Sequence[tuple]) -> List[tuple]:
    return [tuple(_norm(v) for v in r) for r in rows]


def results_match(gold_sql: str, gold_rows: Sequence[tuple], pred_rows: Sequence[tuple]) -> bool:
    g, p = _rows(gold_rows), _rows(pred_rows)
    if re.search(r"order by .* limit", gold_sql, re.I):
        return g == p
    return sorted(map(repr, g)) == sorted(map(repr, p))


def classify_failure(gold_sql: str, pred_sql: Optional[str], gold_rows, pred_rows) -> str:
    """Bucket a wrong answer. 'executes_but_wrong' is the class the critic exists to shrink."""
    if pred_sql is None:
        return "no_executable_query"
    if re.search(r"status\s*=\s*'completed'", gold_sql, re.I) and not re.search(r"status", pred_sql, re.I):
        return "missing_business_rule"
    if len(gold_rows) != len(pred_rows):
        return "wrong_row_count"
    if gold_rows and pred_rows and len(gold_rows[0]) != len(pred_rows[0]):
        return "wrong_column_count"
    return "wrong_values"


def run(limit: Optional[int], dry_run: bool, critic: bool, model: str, out_dir: str) -> dict:
    os.makedirs(os.path.dirname(EVAL_DB), exist_ok=True)
    build_warehouse(EVAL_DB)
    bench = build_benchmark()[: limit or None]
    agent = None if dry_run else AnalystAgent(OllamaLLM(model), EVAL_DB, llm_critic=critic)

    records: List[Dict] = []
    for q in bench:
        gold = run_query(EVAL_DB, q["gold_sql"])
        pred_sql, pred_rows, attempts, verified, error = None, [], 0, None, None
        if dry_run:
            pred_sql, pred_rows, attempts, verified = q["gold_sql"], gold.rows, 1, True
        else:
            try:
                ins = agent.ask(q["question"])
                pred_sql, pred_rows = ins.sql, ins.rows
                attempts, verified = len(ins.attempts), ins.verified
            except (RuntimeError, SQLRejected) as exc:
                error = str(exc)
        ok = pred_sql is not None and results_match(q["gold_sql"], gold.rows, pred_rows)
        records.append({
            "id": q["id"], "category": q["category"], "trap": q["trap"], "question": q["question"],
            "correct": ok, "attempts": attempts, "verified": verified, "pred_sql": pred_sql, "error": error,
            "failure": None if ok else classify_failure(q["gold_sql"], pred_sql, gold.rows, pred_rows),
        })
        print(f"[{q['id']:3d}/{len(bench)}] {'PASS' if ok else 'FAIL'}  {q['question']}")

    report = summarize(records)
    report["config"] = {"model": None if dry_run else model, "dry_run": dry_run, "llm_critic": critic,
                        "n": len(records)}
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, time.strftime("eval_%Y%m%d_%H%M%S.json"))
    with open(path, "w") as f:
        json.dump({"report": report, "records": records}, f, indent=2)
    report["path"] = path
    return report


def summarize(records: List[Dict]) -> dict:
    def acc(rs):
        return round(sum(r["correct"] for r in rs) / len(rs), 4) if rs else None

    by_cat = defaultdict(list)
    for r in records:
        by_cat[r["category"]].append(r)
    first_try = [r for r in records if r["attempts"] == 1]
    return {
        "accuracy": acc(records),
        "accuracy_trap_questions": acc([r for r in records if r["trap"]]),
        "accuracy_other_questions": acc([r for r in records if not r["trap"]]),
        "accuracy_by_category": {c: acc(rs) for c, rs in sorted(by_cat.items())},
        "first_attempt_share": round(len(first_try) / len(records), 4) if records else None,
        "avg_attempts": round(sum(r["attempts"] for r in records) / len(records), 2) if records else None,
        "failure_modes": dict(Counter(r["failure"] for r in records if r["failure"])),
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-critic", action="store_true", help="disable the LLM critic (lint rules still run)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--out", default=os.path.join(ROOT, "evals", "results"))
    a = p.parse_args()
    rep = run(a.limit, a.dry_run, not a.no_critic, a.model, a.out)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
