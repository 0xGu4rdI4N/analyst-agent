"""100-question benchmark with gold SQL.

Questions are generated from templates so every gold query is checked by the tests.
`trap=True` marks questions where a natural-looking query executes but returns the
wrong number (missing status filter, join fan-out, wrong denominator, ...).
"""
from __future__ import annotations

from typing import Dict, List

from analyst_agent.warehouse import CATEGORIES, CHANNELS, PAY_METHODS, REGIONS, SEGMENTS, STATUSES

REV = "SUM(oi.quantity * oi.unit_price)"
REV_FROM = ("FROM order_items oi JOIN orders o ON o.order_id = oi.order_id "
            "JOIN products p ON p.product_id = oi.product_id JOIN customers c ON c.customer_id = o.customer_id "
            "WHERE o.status = 'completed'")
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def build_benchmark() -> List[Dict]:
    qs: List[Dict] = []

    def add(category: str, question: str, sql: str, trap: bool = False) -> None:
        qs.append({"id": len(qs) + 1, "category": category, "question": question,
                   "gold_sql": " ".join(sql.split()), "trap": trap})

    # Simple counts and filters
    add("simple", "How many customers are there in total?", "SELECT COUNT(*) FROM customers")
    add("simple", "How many products do we sell?", "SELECT COUNT(*) FROM products")
    add("simple", "How many orders have been placed in total?", "SELECT COUNT(*) FROM orders")
    for r in REGIONS:
        add("simple", f"How many customers are in the {r} region?",
            f"SELECT COUNT(*) FROM customers WHERE region = '{r}'")
    for s in STATUSES:
        add("simple", f"How many orders have status {s}?", f"SELECT COUNT(*) FROM orders WHERE status = '{s}'")
    for r in REGIONS:
        add("simple", f"How many customers in {r} signed up during 2023?",
            f"SELECT COUNT(*) FROM customers WHERE region = '{r}' AND signup_date LIKE '2023-%'")
    for ch in CHANNELS:
        add("simple", f"How many cancelled orders came through the {ch} channel?",
            f"SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND channel = '{ch}'")
    for m in PAY_METHODS:
        add("simple", f"What is the total amount paid by {m}?",
            f"SELECT ROUND(SUM(amount), 2) FROM payments WHERE method = '{m}'")

    # Revenue (business-rule traps: only completed orders count)
    add("revenue", "What is our total revenue?", f"SELECT ROUND({REV}, 2) {REV_FROM}", trap=True)
    for cat in CATEGORIES:
        add("revenue", f"What is the revenue from the {cat} category?",
            f"SELECT ROUND({REV}, 2) {REV_FROM} AND p.category = '{cat}'", trap=True)
    for ch in CHANNELS:
        add("revenue", f"What is the revenue from the {ch} channel?",
            f"SELECT ROUND({REV}, 2) {REV_FROM} AND o.channel = '{ch}'", trap=True)
    for r in REGIONS:
        add("revenue", f"What is the revenue from customers in the {r} region?",
            f"SELECT ROUND({REV}, 2) {REV_FROM} AND c.region = '{r}'", trap=True)
    for i, mname in enumerate(MONTHS, 1):
        add("time", f"What was the revenue in {mname} 2024?",
            f"SELECT ROUND({REV}, 2) {REV_FROM} AND strftime('%Y-%m', o.order_date) = '2024-{i:02d}'", trap=True)

    # Group-by breakdowns
    add("groupby", "Show revenue by product category.",
        f"SELECT p.category, ROUND({REV}, 2) {REV_FROM} GROUP BY p.category", trap=True)
    add("groupby", "Show revenue by sales channel.",
        f"SELECT o.channel, ROUND({REV}, 2) {REV_FROM} GROUP BY o.channel", trap=True)
    add("groupby", "Show revenue by customer region.",
        f"SELECT c.region, ROUND({REV}, 2) {REV_FROM} GROUP BY c.region", trap=True)
    add("groupby", "How many orders are there per status?", "SELECT status, COUNT(*) FROM orders GROUP BY status")
    add("groupby", "How many customers are in each segment?",
        "SELECT segment, COUNT(*) FROM customers GROUP BY segment")
    add("groupby", "How many units were sold per category in completed orders?",
        "SELECT p.category, SUM(oi.quantity) FROM order_items oi JOIN orders o ON o.order_id = oi.order_id "
        "JOIN products p ON p.product_id = oi.product_id WHERE o.status = 'completed' GROUP BY p.category")
    for cat in CATEGORIES:
        add("revenue", f"What is the gross margin for {cat}?",
            f"SELECT ROUND({REV} - SUM(oi.quantity * p.cost), 2) {REV_FROM} AND p.category = '{cat}'", trap=True)

    # Cross-dimension revenue
    for cat in CATEGORIES:
        for ch in CHANNELS:
            add("crossdim", f"What is the {cat} revenue on the {ch} channel?",
                f"SELECT ROUND({REV}, 2) {REV_FROM} AND p.category = '{cat}' AND o.channel = '{ch}'", trap=True)

    # Ratios and averages (fan-out and denominator traps)
    for seg in SEGMENTS:
        add("ratio", f"What is the average order value for {seg} customers?",
            f"SELECT ROUND({REV} * 1.0 / COUNT(DISTINCT o.order_id), 2) {REV_FROM} AND c.segment = '{seg}'",
            trap=True)
    for ch in CHANNELS:
        add("ratio", f"What is the cancellation rate for the {ch} channel?",
            f"SELECT ROUND(SUM(status = 'cancelled') * 1.0 / COUNT(*), 4) FROM orders WHERE channel = '{ch}'",
            trap=True)

    # Top-k
    for n in (3, 5, 10):
        add("topk", f"Which are the top {n} products by revenue?",
            f"SELECT p.name, ROUND({REV}, 2) AS rev {REV_FROM} GROUP BY p.product_id ORDER BY rev DESC LIMIT {n}",
            trap=True)
    for n in (3, 5):
        add("topk", f"Who are the top {n} customers by revenue?",
            f"SELECT c.name, ROUND({REV}, 2) AS rev {REV_FROM} GROUP BY c.customer_id ORDER BY rev DESC LIMIT {n}",
            trap=True)

    # Existence / anti-joins / thresholds
    add("join", "How many customers have never placed an order?",
        "SELECT COUNT(*) FROM customers c WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id)")
    for k in (2, 3, 5):
        add("join", f"How many customers have more than {k} completed orders?",
            f"SELECT COUNT(*) FROM (SELECT customer_id FROM orders WHERE status = 'completed' "
            f"GROUP BY customer_id HAVING COUNT(*) > {k})")
    add("join", "How many orders were paid in more than one instalment?",
        "SELECT COUNT(*) FROM (SELECT order_id FROM payments GROUP BY order_id HAVING COUNT(*) > 1)",
        trap=True)
    for r in REGIONS:
        add("ratio", f"What share of {r} customers with a completed order bought more than once?",
            "SELECT ROUND(SUM(n > 1) * 1.0 / COUNT(*), 4) FROM (SELECT o.customer_id, COUNT(*) AS n "
            f"FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
            f"WHERE o.status = 'completed' AND c.region = '{r}' GROUP BY o.customer_id)", trap=True)

    # Fill to exactly 100 with per-category refund rates
    for cat in CATEGORIES:
        add("ratio", f"What share of orders containing {cat} items were refunded?",
            "SELECT ROUND(COUNT(DISTINCT CASE WHEN o.status = 'refunded' THEN o.order_id END) * 1.0 "
            "/ COUNT(DISTINCT o.order_id), 4) FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
            f"JOIN products p ON p.product_id = oi.product_id WHERE p.category = '{cat}'", trap=True)

    for ch in CHANNELS:
        add("ratio", f"What is the average number of units per completed order on the {ch} channel?",
            "SELECT ROUND(SUM(oi.quantity) * 1.0 / COUNT(DISTINCT o.order_id), 2) FROM orders o "
            f"JOIN order_items oi ON oi.order_id = o.order_id WHERE o.status = 'completed' AND o.channel = '{ch}'",
            trap=True)
    return qs
