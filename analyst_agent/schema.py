"""Schema grounding: introspect the warehouse and render a prompt-ready description."""
from __future__ import annotations

import sqlite3
from typing import Dict, List

# Business rules the model cannot infer from DDL alone. Queries that violate these
# execute fine but return wrong numbers, which is the failure mode the critic targets.
GLOSSARY = """\
Business definitions (apply unless the question says otherwise):
- Revenue = SUM(order_items.quantity * order_items.unit_price) over orders with orders.status = 'completed'.
  Cancelled, refunded and pending orders never count towards revenue.
- Average order value (AOV) = revenue / number of completed orders (count each order once).
- Gross margin = revenue - SUM(order_items.quantity * products.cost), completed orders only.
- Order counts count each order once; joining order_items multiplies rows (one per line),
  so use COUNT(DISTINCT orders.order_id) after such a join.
- orders.discount_amount is per ORDER, not per line: never SUM it after joining order_items.
- payments can have several rows per order (instalments).
- Dates are ISO text (YYYY-MM-DD); use strftime / substr for month and year logic.
- Cancellation rate = cancelled orders / all orders. Refund rate = refunded orders / all orders.
"""

_LOW_CARD = 12


def introspect(db_path: str) -> Dict[str, dict]:
    """Return {table: {columns, foreign_keys, rows, samples}} for every table."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out: Dict[str, dict] = {}
        for t in tables:
            cols = [(r[1], r[2], bool(r[5])) for r in conn.execute(f"PRAGMA table_info({t})")]
            fks = [(r[3], r[2], r[4]) for r in conn.execute(f"PRAGMA foreign_key_list({t})")]
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            samples: Dict[str, List[str]] = {}
            for name, ctype, _pk in cols:
                if ctype.upper() != "TEXT":
                    continue
                vals = [r[0] for r in conn.execute(
                    f"SELECT DISTINCT {name} FROM {t} ORDER BY 1 LIMIT {_LOW_CARD + 1}")]
                if len(vals) <= _LOW_CARD:
                    samples[name] = vals
                else:
                    ex = conn.execute(f"SELECT {name} FROM {t} LIMIT 2").fetchall()
                    samples[name] = [f"e.g. {r[0]}" for r in ex]
            out[t] = {"columns": cols, "foreign_keys": fks, "rows": n, "samples": samples}
        return out
    finally:
        conn.close()


def render_schema(db_path: str, with_glossary: bool = True) -> str:
    lines = ["SQLite schema (read-only):"]
    for t, info in introspect(db_path).items():
        lines.append(f"\nTABLE {t}  ({info['rows']} rows)")
        for name, ctype, pk in info["columns"]:
            extra = " PRIMARY KEY" if pk else ""
            s = info["samples"].get(name)
            hint = f"  -- values: {', '.join(s)}" if s else ""
            lines.append(f"  {name} {ctype}{extra}{hint}")
        for col, ref_t, ref_c in info["foreign_keys"]:
            lines.append(f"  FOREIGN KEY {col} -> {ref_t}.{ref_c}")
    if with_glossary:
        lines.append("\n" + GLOSSARY)
    return "\n".join(lines)
