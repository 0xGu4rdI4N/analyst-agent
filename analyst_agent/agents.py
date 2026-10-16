"""Planner -> Executor -> Critic loop that turns a business question into a checked SQL insight."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .lint import lint
from .llm import LLM, extract_json, extract_sql
from .schema import render_schema
from .sql_guard import QueryResult, SQLRejected, run_query

PLANNER_SYSTEM = """You are the planning step of a data-analysis agent working on a SQLite warehouse.
Given a business question, produce a short analysis plan as JSON with keys:
  "tables": tables needed, "joins": join conditions, "metric": the exact metric definition,
  "filters": filters including any business-rule filters, "grain": what one output row represents,
  "pitfalls": ways this query could silently return a wrong number.
Respond with JSON only.

{schema}"""

EXECUTOR_SYSTEM = """You write one SQLite SELECT query that answers the question, following the plan.
Use only tables and columns in the schema. Follow the business definitions exactly.
Return the query in a ```sql fenced block and nothing else.

{schema}"""

CRITIC_SYSTEM = """You review a SQL query that executed successfully. Executing is not the same as being correct.
Check the query and a preview of its result against the question and the business definitions:
metric definition, filters, join fan-out, grain, NULL handling, ordering and limits.
Respond with JSON only: {{"verdict": "ok" | "revise", "issues": ["..."]}}.
Only say "revise" for concrete, fixable problems.

{schema}"""

INSIGHT_SYSTEM = """You turn a query result into a short business insight.
Use only the numbers in the result. Respond with JSON only:
{"headline": "one sentence answering the question", "insight": "1-3 sentences of context", "caveats": ["..."]}"""


@dataclass
class Attempt:
    sql: str
    ok: bool
    error: Optional[str] = None
    issues: List[str] = field(default_factory=list)
    rows: int = 0


@dataclass
class Insight:
    question: str
    sql: str
    columns: List[str]
    rows: List[tuple]
    headline: str
    insight: str
    caveats: List[str]
    plan: Dict[str, Any]
    attempts: List[Attempt]
    verified: bool  # True only if the final query passed every critic check

    def to_dict(self) -> dict:
        return {
            "question": self.question, "sql": self.sql, "columns": self.columns,
            "rows": [list(r) for r in self.rows], "headline": self.headline,
            "insight": self.insight, "caveats": self.caveats, "plan": self.plan,
            "verified": self.verified,
            "attempts": [a.__dict__ for a in self.attempts],
        }


def _preview(result: QueryResult, n: int = 15) -> str:
    lines = [" | ".join(result.columns)]
    lines += [" | ".join(str(v) for v in r) for r in result.rows[:n]]
    if len(result.rows) > n:
        lines.append(f"... ({len(result.rows)} rows total)")
    return "\n".join(lines)


class AnalystAgent:
    def __init__(self, llm: LLM, db_path: str, max_attempts: int = 4, llm_critic: bool = True):
        self.llm = llm
        self.db_path = db_path
        self.max_attempts = max_attempts
        self.llm_critic = llm_critic
        self.schema = render_schema(db_path)

    # -- stages ---------------------------------------------------------------
    def plan(self, question: str) -> Dict[str, Any]:
        raw = self.llm.complete(PLANNER_SYSTEM.format(schema=self.schema), f"Question: {question}")
        return extract_json(raw) or {"raw": raw.strip()}

    def write_sql(self, question: str, plan: Dict[str, Any], feedback: List[str], last_sql: Optional[str]) -> str:
        user = f"Question: {question}\n\nPlan: {plan}"
        if feedback and last_sql:
            user += (f"\n\nYour previous query:\n```sql\n{last_sql}\n```\n"
                     "It was rejected for these reasons. Fix every one and return a corrected query:\n- "
                     + "\n- ".join(feedback))
        return extract_sql(self.llm.complete(EXECUTOR_SYSTEM.format(schema=self.schema), user))

    def critique(self, question: str, sql: str, result: QueryResult) -> List[str]:
        issues = lint(question, sql, result)
        if issues or not self.llm_critic:
            return issues
        raw = self.llm.complete(
            CRITIC_SYSTEM.format(schema=self.schema),
            f"Question: {question}\n\nSQL:\n{sql}\n\nResult preview:\n{_preview(result)}")
        verdict = extract_json(raw) or {}
        if str(verdict.get("verdict", "ok")).lower() == "revise":
            return [str(i) for i in verdict.get("issues", [])] or ["Critic requested a revision."]
        return []

    def summarize(self, question: str, result: QueryResult, sql: str) -> Dict[str, Any]:
        raw = self.llm.complete(
            INSIGHT_SYSTEM,
            f"Question: {question}\n\nSQL:\n{sql}\n\nResult:\n{_preview(result, 25)}")
        data = extract_json(raw)
        if not isinstance(data, dict) or "headline" not in data:
            return {"headline": f"Query returned {len(result.rows)} row(s).", "insight": "",
                    "caveats": ["Insight text could not be generated; see the table."]}
        data.setdefault("insight", "")
        data.setdefault("caveats", [])
        return data

    # -- orchestration -------------------------------------------------------------
    def ask(self, question: str) -> Insight:
        plan = self.plan(question)
        attempts: List[Attempt] = []
        feedback: List[str] = []
        last_sql: Optional[str] = None
        best: Optional[tuple] = None  # (sql, result) from the latest query that ran
        verified = False

        for _ in range(self.max_attempts):
            sql = self.write_sql(question, plan, feedback, last_sql)
            last_sql = sql
            try:
                result = run_query(self.db_path, sql)
            except SQLRejected as exc:
                attempts.append(Attempt(sql, False, error=str(exc)))
                feedback = [f"The query failed to execute: {exc}"]
                continue
            issues = self.critique(question, sql, result)
            attempts.append(Attempt(sql, True, issues=issues, rows=len(result.rows)))
            best = (sql, result)
            if not issues:
                verified = True
                break
            feedback = issues

        if best is None:
            raise RuntimeError(f"No executable query after {self.max_attempts} attempts: "
                               f"{attempts[-1].error if attempts else 'n/a'}")
        sql, result = best
        summary = self.summarize(question, result, sql)
        caveats = list(summary["caveats"])
        if not verified:
            caveats.append("Unverified: the critic still had open concerns after the final attempt: "
                           + "; ".join(attempts[-1].issues))
        return Insight(question, sql, result.columns, result.rows, summary["headline"],
                       summary["insight"], caveats, plan, attempts, verified)
