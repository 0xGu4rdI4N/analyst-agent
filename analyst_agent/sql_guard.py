"""Read-only, time- and row-bounded SQL execution."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, List, Tuple

_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}


class SQLRejected(Exception):
    """Raised when a query is unsafe or fails to execute."""


@dataclass
class QueryResult:
    columns: List[str]
    rows: List[Tuple[Any, ...]]
    truncated: bool = False
    elapsed_s: float = 0.0
    notes: List[str] = field(default_factory=list)


def _authorizer(action, *_args):
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def run_query(db_path: str, sql: str, max_rows: int = 1000, timeout_s: float = 5.0) -> QueryResult:
    """Run one SELECT statement against a read-only connection.

    Defence in depth: the file is opened mode=ro, an authorizer denies anything
    but SELECT/READ/FUNCTION, sqlite3 refuses multiple statements, and a
    progress handler aborts runaway queries.
    """
    sql = sql.strip().rstrip(";")
    if not sql:
        raise SQLRejected("empty query")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        conn.set_authorizer(_authorizer)
        deadline = time.monotonic() + timeout_s
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        t0 = time.monotonic()
        try:
            cur = conn.execute(sql)
            fetched = cur.fetchmany(max_rows + 1)
        except (sqlite3.Error, sqlite3.Warning) as exc:
            raise SQLRejected(f"{type(exc).__name__}: {exc}") from exc
        cols = [d[0] for d in (cur.description or [])]
        truncated = len(fetched) > max_rows
        return QueryResult(cols, fetched[:max_rows], truncated, time.monotonic() - t0)
    finally:
        conn.close()
