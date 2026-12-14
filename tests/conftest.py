"""Shared setup for the tests. pytest loads this file automatically."""

import contextlib
import contextvars
import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError

import db_setup
import server

TEST_DATABASE = "shop_test"

# The store project owns these two tables. The tests need their own copy.
STORE_TABLES = [
    """CREATE TABLE IF NOT EXISTS products (
           id SERIAL PRIMARY KEY, name TEXT NOT NULL,
           price NUMERIC(10, 2) NOT NULL CHECK (price > 0),
           quantity INTEGER NOT NULL CHECK (quantity >= 0),
           category TEXT NOT NULL DEFAULT 'General')""",
    "CREATE UNIQUE INDEX IF NOT EXISTS products_name ON products (lower(name))",
    """CREATE TABLE IF NOT EXISTS stock_changes (
           id SERIAL PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products (id),
           change INTEGER NOT NULL, reason TEXT NOT NULL,
           created_at TIMESTAMPTZ NOT NULL DEFAULT now(), price NUMERIC(10, 2))""",
]


def admin(dbname: str, **kwargs):
    return psycopg.connect(
        dbname=dbname, user=os.environ["ADMIN_PGUSER"], password=os.environ["ADMIN_PGPASSWORD"], **kwargs
    )


@pytest.fixture(scope="session", autouse=True)
def test_database():
    # Safety check: the tests empty the tables, so they must never run on real data
    assert os.environ.get("PGDATABASE") == TEST_DATABASE, "Run the tests with docker compose"

    with admin("store", autocommit=True) as db:
        if not db.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DATABASE,)).fetchone():
            db.execute("CREATE DATABASE shop_test")
    with admin(TEST_DATABASE) as db:
        for statement in STORE_TABLES:
            db.execute(statement)
        db_setup.migrate(db, os.environ["SHOP_DB_PASSWORD"])


@pytest.fixture(autouse=True)
def fresh_data(test_database):
    """Every test starts with: customers Asha (1) and Ravi (2), 20 Rice at ₹60 and 5 Soap at ₹30."""
    with admin(TEST_DATABASE) as db:
        db.execute("TRUNCATE order_items, orders, customers, stock_changes, products RESTART IDENTITY")
        db.execute("INSERT INTO products (name, price, quantity) VALUES ('Rice', 60, 20), ('Soap', 30, 5)")
        db.execute(
            "INSERT INTO customers (name, token_hash) VALUES ('Asha', %s), ('Ravi', %s)",
            (db_setup.token_hash("token-asha"), db_setup.token_hash("token-ravi")),
        )


ASHA, RAVI = 1, 2


@contextlib.contextmanager
def as_customer(customer_id: int):
    token = AccessToken(
        token="test", client_id=f"customer-{customer_id}", scopes=["customer"], claims={"customer_id": customer_id}
    )
    saved = auth_context_var.set(AuthenticatedUser(token))
    try:
        yield
    finally:
        auth_context_var.reset(saved)


def stock(name: str) -> int:
    with admin(TEST_DATABASE) as db:
        return db.execute("SELECT quantity FROM products WHERE name = %s", (name,)).fetchone()[0]


def set_status(order_id: int, status: str) -> None:
    with admin(TEST_DATABASE) as db:
        db.execute("UPDATE orders SET status = %s WHERE id = %s", (status, order_id))


def in_threads(*functions):
    """Run the functions at the same moment, each as the current customer. Returns 'ok' or 'refused' for each."""

    def attempt(function):
        try:
            function()
            return "ok"
        except ToolError:
            return "refused"

    with ThreadPoolExecutor(len(functions)) as pool:
        futures = [pool.submit(contextvars.copy_context().run, attempt, f) for f in functions]
        return [f.result() for f in futures]
