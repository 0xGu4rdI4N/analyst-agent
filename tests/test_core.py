import pytest

from analyst_agent.lint import lint
from analyst_agent.schema import render_schema
from analyst_agent.sql_guard import QueryResult, SQLRejected, run_query
from analyst_agent.warehouse import build_warehouse
from evals.benchmark import build_benchmark
from evals.run_eval import classify_failure, results_match


def test_warehouse_is_deterministic(tmp_path):
    a = build_warehouse(str(tmp_path / "a.db"), seed=3, n_orders=200)
    b = build_warehouse(str(tmp_path / "b.db"), seed=3, n_orders=200)
    q = "SELECT SUM(quantity * unit_price) FROM order_items"
    assert run_query(a, q).rows == run_query(b, q).rows


@pytest.mark.parametrize("sql", [
    "DROP TABLE orders", "DELETE FROM orders", "INSERT INTO customers VALUES (1,'x','North','consumer','2024-01-01')",
    "UPDATE orders SET status='completed'", "SELECT 1; DROP TABLE orders", "ATTACH DATABASE ':memory:' AS x",
    "PRAGMA writable_schema = 1",
])
def test_guard_blocks_writes(db_path, sql):
    with pytest.raises(SQLRejected):
        run_query(db_path, sql)
    assert run_query(db_path, "SELECT COUNT(*) FROM orders").rows[0][0] > 0


def test_guard_row_cap_and_timeout(db_path):
    r = run_query(db_path, "SELECT * FROM order_items", max_rows=10)
    assert len(r.rows) == 10 and r.truncated
    with pytest.raises(SQLRejected):
        run_query(db_path, "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c",
                  timeout_s=0.2)


def test_schema_grounding_mentions_values_and_rules(db_path):
    s = render_schema(db_path)
    assert "TABLE order_items" in s and "completed" in s and "Revenue =" in s


def test_benchmark_is_100_unique_questions_and_gold_runs(db_path):
    bench = build_benchmark()
    assert len(bench) == 100
    assert len({q["question"] for q in bench}) == 100
    for q in bench:
        res = run_query(db_path, q["gold_sql"])
        assert res.rows, f"gold SQL for #{q['id']} returned nothing: {q['question']}"


def test_trap_questions_are_actually_traps(db_path):
    """A naive query (no status filter) must differ from gold on revenue questions."""
    naive = run_query(db_path, "SELECT ROUND(SUM(quantity * unit_price), 2) FROM order_items").rows
    gold = run_query(db_path, build_benchmark()[0 + 21]["gold_sql"]).rows  # 'total revenue'
    assert naive != gold


def _r(cols, rows, truncated=False):
    return QueryResult(cols, rows, truncated)


def test_lint_rules():
    assert lint("q", "SELECT 1", _r(["a"], []))[0].startswith("The query returned no rows")
    assert any("never filters orders.status" in i
               for i in lint("What is our revenue?", "SELECT SUM(unit_price) FROM order_items", _r(["s"], [(1.0,)])))
    assert not lint("What is our revenue?", "SELECT SUM(x) FROM t WHERE status='completed'", _r(["s"], [(1.0,)]))
    fan = lint("How many orders per channel?",
               "SELECT channel, COUNT(order_id) FROM orders o JOIN order_items oi USING(order_id) GROUP BY channel",
               _r(["c", "n"], [("web", 3), ("app", 2)]))
    assert any("counts line items" in i for i in fan)
    assert any("top 3" in i for i in lint("Top 3 products?", "SELECT 1", _r(["a"], [(1,), (2,)])))
    assert any("NULL in every row" in i for i in lint("q", "SELECT 1", _r(["a"], [(None,), (None,)])))


def test_results_match_semantics():
    assert results_match("SELECT 1", [(1.001,)], [(1.0,)])
    assert results_match("SELECT x", [("a", 1), ("b", 2)], [("b", 2), ("a", 1)])
    assert not results_match("SELECT x ORDER BY y LIMIT 2", [("a",), ("b",)], [("b",), ("a",)])


def test_failure_classification():
    gold_sql = "SELECT SUM(x) FROM o WHERE status = 'completed'"
    assert classify_failure(gold_sql, None, [], []) == "no_executable_query"
    assert classify_failure(gold_sql, "SELECT SUM(x) FROM o", [(1,)], [(2,)]) == "missing_business_rule"
    assert classify_failure("SELECT 1", "SELECT 2", [(1,)], [(2,)]) == "wrong_values"
