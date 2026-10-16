"""Deterministic checks for queries that execute but are probably wrong.

Each rule returns a human-readable issue the executor can act on. These encode the
warehouse's business rules (see schema.GLOSSARY) and common SQL logic traps.
"""
from __future__ import annotations

import re
from typing import List

from .sql_guard import QueryResult

_REVENUE_WORDS = re.compile(r"\b(revenue|sales|aov|average order value|gross margin|margin)\b", re.I)
_GROUPING_WORDS = re.compile(r"\b(by|per|each|every|breakdown)\b", re.I)
_TOP_N = re.compile(r"\btop\s+(\d+)\b", re.I)


def lint(question: str, sql: str, result: QueryResult) -> List[str]:
    issues: List[str] = []
    low = sql.lower()

    if not result.rows:
        issues.append("The query returned no rows. Check filters, join keys and literal values "
                      "(e.g. status/region spellings) against the schema's listed values.")
        return issues

    for i, col in enumerate(result.columns):
        if all(r[i] is None for r in result.rows):
            issues.append(f"Column '{col}' is NULL in every row; a join or aggregate is probably wrong.")

    if _REVENUE_WORDS.search(question) and "status" not in low:
        issues.append("The question is about revenue/sales but the SQL never filters orders.status. "
                      "Business rule: only orders with status = 'completed' count.")

    if "order_items" in low:
        if re.search(r"count\(\s*(?:o\.)?order_id\s*\)", low):
            issues.append("COUNT(order_id) after joining order_items counts line items, not orders. "
                          "Use COUNT(DISTINCT orders.order_id).")
        if re.search(r"sum\(\s*(?:\w+\.)?discount_amount\s*\)", low):
            issues.append("SUM(discount_amount) after joining order_items double-counts the per-order "
                          "discount once per line. Aggregate discounts at order level.")

    if "payments" in low and "order_items" in low and "(select" not in low:
        issues.append("Joining both payments and order_items fans out rows (orders x lines x instalments); "
                      "aggregate one side in a subquery first.")

    m = _TOP_N.search(question)
    if m and len(result.rows) != int(m.group(1)):
        issues.append(f"The question asks for the top {m.group(1)} but {len(result.rows)} rows came back.")

    if (_GROUPING_WORDS.search(question) and not m and len(result.rows) == 1
            and "group by" not in low and len(result.columns) <= 2):
        issues.append("The question asks for a breakdown but the query returned a single row; "
                      "a GROUP BY is probably missing.")

    if result.truncated:
        issues.append("Result was truncated at the row cap; add aggregation or a LIMIT.")
    return issues
