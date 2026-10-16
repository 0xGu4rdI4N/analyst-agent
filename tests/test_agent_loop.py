import json

import pytest

from analyst_agent.agents import AnalystAgent
from analyst_agent.llm import ScriptedLLM, extract_json, extract_sql

PLAN = json.dumps({"tables": ["orders"], "metric": "count"})
INSIGHT = json.dumps({"headline": "H", "insight": "I", "caveats": []})
OK = json.dumps({"verdict": "ok", "issues": []})


def sql(s):
    return f"```sql\n{s}\n```"


def test_extractors():
    assert extract_sql("here:\n```sql\nSELECT 1;\n```") == "SELECT 1"
    assert extract_sql("SELECT 2") == "SELECT 2"
    assert extract_json('noise ```json\n{"a": 1}\n``` tail') == {"a": 1}
    assert extract_json("no json") is None


def test_clean_first_attempt(db_path):
    llm = ScriptedLLM([PLAN, sql("SELECT COUNT(*) FROM customers"), OK, INSIGHT])
    out = AnalystAgent(llm, db_path).ask("How many customers?")
    assert out.verified and len(out.attempts) == 1 and out.rows == [(400,)]
    assert out.headline == "H"


def test_recovers_from_execution_error(db_path):
    llm = ScriptedLLM([PLAN, sql("SELECT COUNT(*) FROM customer"), sql("SELECT COUNT(*) FROM customers"),
                       OK, INSIGHT])
    out = AnalystAgent(llm, db_path).ask("How many customers?")
    assert out.verified and [a.ok for a in out.attempts] == [False, True]
    assert "no such table" in llm.calls[2]["user"]  # the error was fed back to the executor


def test_critic_catches_executes_but_wrong(db_path):
    """The first query runs fine but ignores the 'completed only' rule; lint must reject it."""
    wrong = "SELECT ROUND(SUM(quantity * unit_price), 2) FROM order_items"
    right = ("SELECT ROUND(SUM(oi.quantity * oi.unit_price), 2) FROM order_items oi "
             "JOIN orders o ON o.order_id = oi.order_id WHERE o.status = 'completed'")
    llm = ScriptedLLM([PLAN, sql(wrong), sql(right), OK, INSIGHT])
    out = AnalystAgent(llm, db_path).ask("What is our total revenue?")
    assert out.verified and len(out.attempts) == 2
    assert out.attempts[0].ok and out.attempts[0].issues  # ran, but flagged
    assert out.sql == right


def test_llm_critic_can_request_revision(db_path):
    revise = json.dumps({"verdict": "revise", "issues": ["wrong grain"]})
    llm = ScriptedLLM([PLAN, sql("SELECT COUNT(*) FROM customers"), revise,
                       sql("SELECT COUNT(*) FROM customers WHERE 1=1"), OK, INSIGHT])
    out = AnalystAgent(llm, db_path).ask("How many customers?")
    assert out.verified and len(out.attempts) == 2 and "wrong grain" in llm.calls[3]["user"]


def test_unverified_when_issues_persist(db_path):
    wrong = "SELECT SUM(unit_price) FROM order_items"
    llm = ScriptedLLM([PLAN] + [sql(wrong)] * 2 + [INSIGHT])
    out = AnalystAgent(llm, db_path, max_attempts=2).ask("What is our revenue?")
    assert not out.verified
    assert any("Unverified" in c for c in out.caveats)


def test_raises_when_nothing_executes(db_path):
    llm = ScriptedLLM([PLAN] + [sql("SELECT * FROM nope")] * 2)
    with pytest.raises(RuntimeError):
        AnalystAgent(llm, db_path, max_attempts=2).ask("anything")


def test_bad_insight_json_falls_back(db_path):
    llm = ScriptedLLM([PLAN, sql("SELECT COUNT(*) FROM customers"), OK, "not json"])
    out = AnalystAgent(llm, db_path).ask("How many customers?")
    assert out.headline.startswith("Query returned 1 row")
