"""Sets up the shop's part of the database.

Run once with: docker compose run --rm --build setup
It is safe to run again.
"""

import hashlib
import os

import psycopg
from psycopg import sql


def token_hash(token: str) -> str:
    """Only the hash of a token is stored, so a leaked database does not leak working tokens."""
    return hashlib.sha256(token.encode()).hexdigest()


def migrate(admin: psycopg.Connection, shop_password: str) -> None:
    """Create the shop's tables, and a database user that can do only what the shop needs."""
    exists = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = 'shop_app'").fetchone()
    verb = "ALTER" if exists else "CREATE"
    admin.execute(sql.SQL(verb + " ROLE shop_app LOGIN PASSWORD {}").format(sql.Literal(shop_password)))

    admin.execute("""
        CREATE TABLE IF NOT EXISTS customers (
            id         SERIAL PRIMARY KEY,
            name       TEXT NOT NULL UNIQUE,
            token_hash TEXT NOT NULL UNIQUE
        )
    """)
    admin.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id          SERIAL PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers (id),
            status      TEXT NOT NULL CHECK (status IN ('placed', 'shipped', 'delivered', 'cancelled')),
            total       NUMERIC(10, 2) NOT NULL DEFAULT 0,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    admin.execute("CREATE INDEX IF NOT EXISTS orders_customer ON orders (customer_id)")
    admin.execute("""
        CREATE TABLE IF NOT EXISTS order_items (
            id         SERIAL PRIMARY KEY,
            order_id   INTEGER NOT NULL REFERENCES orders (id),
            product_id INTEGER NOT NULL REFERENCES products (id),
            quantity   INTEGER NOT NULL CHECK (quantity > 0),
            unit_price NUMERIC(10, 2) NOT NULL
        )
    """)

    # The shop's user gets only these rights. It cannot change prices or read the owner's history.
    for statement in [
        "GRANT SELECT ON products TO shop_app",
        "GRANT UPDATE (quantity) ON products TO shop_app",
        "GRANT INSERT ON stock_changes TO shop_app",
        "GRANT USAGE ON SEQUENCE stock_changes_id_seq TO shop_app",
        "GRANT SELECT ON customers TO shop_app",
        "GRANT SELECT, INSERT ON orders TO shop_app",
        "GRANT UPDATE (status, total) ON orders TO shop_app",
        "GRANT SELECT, INSERT ON order_items TO shop_app",
        "GRANT USAGE ON SEQUENCE orders_id_seq, order_items_id_seq TO shop_app",
    ]:
        admin.execute(statement)


def seed(admin: psycopg.Connection, customers: dict[str, str]) -> str:
    """Add sample customers and, if there are no orders yet, a few sample orders."""
    for name, token in customers.items():
        admin.execute(
            "INSERT INTO customers (name, token_hash) VALUES (%s, %s) "
            "ON CONFLICT (name) DO UPDATE SET token_hash = EXCLUDED.token_hash",
            (name, token_hash(token)),
        )

    if admin.execute("SELECT count(*) FROM orders").fetchone()[0] > 0:
        return "customers updated; orders already exist"
    products = admin.execute("SELECT id, price FROM products ORDER BY id LIMIT 2").fetchall()
    if not products:
        return "customers added; no products yet, so no sample orders"

    first, second = products[0], products[-1]
    ids = {name: admin.execute("SELECT id FROM customers WHERE name = %s", (name,)).fetchone()[0] for name in customers}

    # (customer, status, product, quantity). Sample history only: stock is not changed.
    samples = [
        ("Asha", "delivered", first, 2),
        ("Asha", "shipped", second, 1),
        ("Asha", "placed", first, 1),
        ("Ravi", "placed", first, 3),
    ]
    for name, status, (product_id, price), quantity in samples:
        if name not in ids:
            continue
        order_id = admin.execute(
            "INSERT INTO orders (customer_id, status, total) VALUES (%s, %s, %s) RETURNING id",
            (ids[name], status, price * quantity),
        ).fetchone()[0]
        admin.execute(
            "INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (%s, %s, %s, %s)",
            (order_id, product_id, quantity, price),
        )
    return "customers and sample orders added"


def main() -> None:
    # host and database come from the PGHOST and PGDATABASE settings
    with psycopg.connect(user=os.environ["ADMIN_PGUSER"], password=os.environ["ADMIN_PGPASSWORD"]) as admin:
        migrate(admin, os.environ["SHOP_DB_PASSWORD"])
        result = seed(admin, {"Asha": os.environ["ASHA_TOKEN"], "Ravi": os.environ["RAVI_TOKEN"]})
    print("Setup done:", result)


if __name__ == "__main__":
    main()
