"""Synthetic e-commerce warehouse (SQLite) used as the agent's data source.

The data is generated deterministically from a seed so benchmarks are reproducible.
"""
from __future__ import annotations

import os
import random
import sqlite3
from datetime import date, timedelta

REGIONS = ["North", "South", "East", "West"]
SEGMENTS = ["consumer", "small_business", "enterprise"]
CATEGORIES = ["electronics", "apparel", "home", "beauty", "sports"]
CHANNELS = ["web", "app", "marketplace"]
STATUSES = ["completed", "cancelled", "refunded", "pending"]
PAY_METHODS = ["card", "upi", "netbanking"]

DDL = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    region      TEXT NOT NULL,
    segment     TEXT NOT NULL,
    signup_date TEXT NOT NULL
);
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL,
    cost       REAL NOT NULL
);
CREATE TABLE orders (
    order_id        INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date      TEXT NOT NULL,
    status          TEXT NOT NULL,
    channel         TEXT NOT NULL,
    discount_amount REAL NOT NULL DEFAULT 0
);
CREATE TABLE order_items (
    item_id    INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    quantity   INTEGER NOT NULL,
    unit_price REAL NOT NULL
);
CREATE TABLE payments (
    payment_id INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    method     TEXT NOT NULL,
    amount     REAL NOT NULL,
    paid_at    TEXT NOT NULL
);
CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_items_order ON order_items(order_id);
CREATE INDEX idx_items_product ON order_items(product_id);
CREATE INDEX idx_payments_order ON payments(order_id);
"""


def build_warehouse(db_path: str, seed: int = 7, n_customers: int = 400,
                    n_products: int = 60, n_orders: int = 3000) -> str:
    """Create (overwriting) the warehouse at db_path and return the path."""
    rng = random.Random(seed)
    if os.path.exists(db_path):
        os.remove(db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript(DDL)

    start = date(2023, 1, 1)
    customers = []
    for cid in range(1, n_customers + 1):
        signup = start + timedelta(days=rng.randint(0, 700))
        customers.append((cid, f"Customer {cid:04d}", rng.choice(REGIONS),
                          rng.choices(SEGMENTS, weights=[6, 3, 1])[0], signup.isoformat()))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    products = []
    for pid in range(1, n_products + 1):
        cat = CATEGORIES[(pid - 1) % len(CATEGORIES)]
        products.append((pid, f"{cat.title()} Item {pid:03d}", cat, round(rng.uniform(5, 400), 2)))
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)", products)
    cost = {p[0]: p[3] for p in products}

    # ~15% of customers never order, so "customers with no orders" is non-trivial.
    active = [c[0] for c in customers if rng.random() > 0.15]
    signup_of = {c[0]: date.fromisoformat(c[4]) for c in customers}
    end = date(2024, 12, 31)

    orders, items, payments = [], [], []
    item_id = payment_id = 0
    for oid in range(1, n_orders + 1):
        cid = rng.choice(active)
        lo = signup_of[cid]
        order_date = lo + timedelta(days=rng.randint(0, max((end - lo).days, 0)))
        status = rng.choices(STATUSES, weights=[70, 12, 8, 10])[0]
        channel = rng.choices(CHANNELS, weights=[5, 3, 2])[0]
        n_lines = rng.randint(1, 4)
        total = 0.0
        for _ in range(n_lines):
            item_id += 1
            pid = rng.randint(1, n_products)
            qty = rng.randint(1, 5)
            price = round(cost[pid] * rng.uniform(1.15, 1.9), 2)
            total += qty * price
            items.append((item_id, oid, pid, qty, price))
        discount = round(total * rng.choice([0, 0, 0, 0.05, 0.1]), 2)
        orders.append((oid, cid, order_date.isoformat(), status, channel, discount))
        if status in ("completed", "refunded"):
            # Some orders are paid in two instalments -> payments fan out per order.
            splits = 2 if rng.random() < 0.2 else 1
            net = round(total - discount, 2)
            for s in range(splits):
                payment_id += 1
                amt = round(net / splits, 2)
                paid = order_date + timedelta(days=rng.randint(0, 2))
                payments.append((payment_id, oid, rng.choice(PAY_METHODS), amt, paid.isoformat()))
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    conn.executemany("INSERT INTO payments VALUES (?,?,?,?,?)", payments)
    conn.commit()
    conn.close()
    return db_path
