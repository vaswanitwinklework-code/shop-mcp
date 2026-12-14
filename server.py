from typing import Annotated

import anyio
import psycopg
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from db_setup import token_hash


def connect() -> psycopg.Connection:
    """Open a database connection. The settings come from the PG... variables in compose.yaml."""
    return psycopg.connect()


# ---------- Who is asking? ----------


def find_customer(hashed_token: str):
    with connect() as db:
        return db.execute("SELECT id, name FROM customers WHERE token_hash = %s", (hashed_token,)).fetchone()


class CustomerTokenVerifier:
    """Called by the SDK on every request. Each token belongs to exactly one customer."""

    async def verify_token(self, token: str) -> AccessToken | None:
        row = await anyio.to_thread.run_sync(find_customer, token_hash(token))
        if row is None:
            return None  # unknown token: the request is rejected
        customer_id, name = row
        return AccessToken(
            token=token,
            client_id=f"customer-{customer_id}",
            scopes=["customer"],
            claims={"customer_id": customer_id, "name": name},
        )


def current_customer_id() -> int:
    """The id of the customer making this request. It comes from the token, never from a tool's input."""
    user = get_access_token()
    if user is None or not user.claims or "customer_id" not in user.claims:
        raise ToolError("Please log in first.")
    return user.claims["customer_id"]


mcp = MCPServer(
    "shop",
    token_verifier=CustomerTokenVerifier(),
    # The SDK expects these addresses. There is no separate login server: we hand out the tokens ourselves.
    auth=AuthSettings(
        issuer_url="http://localhost:8002",
        resource_server_url="http://localhost:8002/mcp",
        validate_token_resource=False,
    ),
)


# ---------- Helpers ----------


def money(value) -> str:
    return f"₹{value:.2f}"


def stock_label(quantity: int) -> str:
    if quantity <= 0:
        return "out of stock"
    if quantity <= 5:
        return f"only {quantity} left"
    return "in stock"


class OrderLine(BaseModel):
    name: str = Field(min_length=1, description="Product name, as shown by search_products")
    quantity: int = Field(gt=0, le=20, description="How many to buy")


def check_available(db: psycopg.Connection, line: OrderLine):
    """Return (name, price) if the shop can supply this line, otherwise explain why not."""
    row = db.execute(
        "SELECT name, price, quantity FROM products WHERE lower(name) = lower(%s)", (line.name.strip(),)
    ).fetchone()
    if row is None:
        raise ToolError(f'We do not sell "{line.name}". Use search_products to see what is available.')
    name, price, stock = row
    if stock <= 0:
        raise ToolError(f"Sorry, {name} is out of stock.")
    if stock < line.quantity:
        raise ToolError(f"Sorry, only {stock} of {name} are available, and you asked for {line.quantity}.")
    return name, price


def reason_not_cancellable(db: psycopg.Connection, order_id: int, customer_id: int) -> str:
    # Always filter by customer: someone else's order looks exactly like an order that does not exist
    row = db.execute(
        "SELECT status FROM orders WHERE id = %s AND customer_id = %s", (order_id, customer_id)
    ).fetchone()
    if row is None:
        return f"No order #{order_id} found on your account."
    if row[0] == "cancelled":
        return f"Order #{order_id} is already cancelled."
    return f"Order #{order_id} is already {row[0]}, so it can no longer be cancelled."


# ---------- Tools ----------


@mcp.tool()
def search_products(
    name: Annotated[str, Field(description="Full or part of a product name. Leave empty to list everything")] = "",
    max_price: Annotated[float | None, Field(gt=0, description="Only show products up to this price")] = None,
) -> str:
    """Search the shop's products by name and price, and see whether they are available."""
    with connect() as db:
        rows = db.execute(
            "SELECT name, price, quantity FROM products "
            "WHERE position(lower(%s) in lower(name)) > 0 "
            "AND (%s::numeric IS NULL OR price <= %s::numeric) "
            "ORDER BY name LIMIT 20",
            (name.strip(), max_price, max_price),
        ).fetchall()

    if not rows:
        return "No matching products."
    return "\n".join(f"{n}: {money(p)} ({stock_label(q)})" for n, p, q in rows)


@mcp.tool()
def place_order(
    items: Annotated[list[OrderLine], Field(min_length=1, max_length=10, description="What to buy")],
    confirm: Annotated[bool, Field(description="Must be true to really place the order")] = False,
) -> str:
    """Order products for the logged-in customer. First call it WITHOUT confirm to get a summary, show
    it to the customer, and only after they agree call it again with confirm=true."""
    customer_id = current_customer_id()

    if not confirm:
        with connect() as db:
            lines = [(*check_available(db, line), line.quantity) for line in items]
        total = sum(price * qty for _, price, qty in lines)
        text = "\n".join(f"{qty} x {name} @ {money(price)}" for name, price, qty in lines)
        return (
            f"Order preview:\n{text}\nTotal: {money(total)}\n"
            "Nothing has been ordered yet. Ask the customer to confirm, then call place_order again with confirm=true."
        )

    # One transaction: if any item fails, nothing is ordered and no stock is taken
    with connect() as db:
        order_id = db.execute(
            "INSERT INTO orders (customer_id, status) VALUES (%s, 'placed') RETURNING id", (customer_id,)
        ).fetchone()[0]

        total = 0
        placed = []
        # a fixed order avoids two customers blocking each other when they buy the same products
        for line in sorted(items, key=lambda l: l.name.strip().lower()):
            # Check and reduce stock in ONE statement, so two orders can't both take the last item
            row = db.execute(
                "UPDATE products SET quantity = quantity - %s "
                "WHERE lower(name) = lower(%s) AND quantity >= %s RETURNING id, name, price",
                (line.quantity, line.name.strip(), line.quantity),
            ).fetchone()
            if row is None:
                check_available(db, line)  # raises the right message
                raise ToolError(f"Sorry, {line.name} is no longer available in that quantity.")

            product_id, name, price = row
            db.execute(
                "INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (%s, %s, %s, %s)",
                (order_id, product_id, line.quantity, price),
            )
            db.execute(
                "INSERT INTO stock_changes (product_id, change, reason, price) VALUES (%s, %s, 'order', %s)",
                (product_id, -line.quantity, price),
            )
            total += price * line.quantity
            placed.append(f"{line.quantity} x {name} @ {money(price)}")

        db.execute("UPDATE orders SET total = %s WHERE id = %s", (total, order_id))

    return f"Order #{order_id} placed:\n" + "\n".join(placed) + f"\nTotal: {money(total)}\nStatus: placed"


@mcp.tool()
def list_my_orders() -> str:
    """List the logged-in customer's most recent orders."""
    customer_id = current_customer_id()
    with connect() as db:
        rows = db.execute(
            "SELECT id, status, total, created_at FROM orders WHERE customer_id = %s ORDER BY id DESC LIMIT 10",
            (customer_id,),
        ).fetchall()
    if not rows:
        return "You have no orders yet."
    return "\n".join(f"Order #{i}: {status}, {money(total)}, {created:%Y-%m-%d}" for i, status, total, created in rows)


@mcp.tool()
def track_order(order_id: Annotated[int, Field(gt=0, description="The order number")]) -> str:
    """Show the status and items of one of the logged-in customer's orders."""
    customer_id = current_customer_id()
    with connect() as db:
        order = db.execute(
            "SELECT status, total, created_at FROM orders WHERE id = %s AND customer_id = %s",
            (order_id, customer_id),
        ).fetchone()
        if order is None:
            return f"No order #{order_id} found on your account."
        items = db.execute(
            "SELECT p.name, i.quantity, i.unit_price FROM order_items i "
            "JOIN products p ON p.id = i.product_id WHERE i.order_id = %s ORDER BY i.id",
            (order_id,),
        ).fetchall()

    status, total, created = order
    lines = "\n".join(f"  {q} x {n} @ {money(p)}" for n, q, p in items)
    return f"Order #{order_id}: {status}, placed on {created:%Y-%m-%d}\n{lines}\nTotal: {money(total)}"


@mcp.tool()
def cancel_order(
    order_id: Annotated[int, Field(gt=0, description="The order number")],
    confirm: Annotated[bool, Field(description="Must be true to really cancel")] = False,
) -> str:
    """Cancel one of the logged-in customer's orders. Only possible while its status is 'placed'.
    First call it WITHOUT confirm, tell the customer what will be cancelled, and only after they
    agree call it again with confirm=true."""
    customer_id = current_customer_id()

    if not confirm:
        with connect() as db:
            order = db.execute(
                "SELECT status, total FROM orders WHERE id = %s AND customer_id = %s", (order_id, customer_id)
            ).fetchone()
            if order is None or order[0] != "placed":
                raise ToolError(reason_not_cancellable(db, order_id, customer_id))
        return (
            f"This will cancel order #{order_id} ({money(order[1])}). Nothing has been cancelled yet. "
            "Ask the customer to confirm, then call cancel_order again with confirm=true."
        )

    with connect() as db:
        # Changing the status first means two cancellations at once can't both put the stock back
        row = db.execute(
            "UPDATE orders SET status = 'cancelled' WHERE id = %s AND customer_id = %s AND status = 'placed' "
            "RETURNING id",
            (order_id, customer_id),
        ).fetchone()
        if row is None:
            raise ToolError(reason_not_cancellable(db, order_id, customer_id))

        for product_id, quantity, price in db.execute(
            "SELECT product_id, quantity, unit_price FROM order_items WHERE order_id = %s", (order_id,)
        ).fetchall():
            db.execute("UPDATE products SET quantity = quantity + %s WHERE id = %s", (quantity, product_id))
            db.execute(
                "INSERT INTO stock_changes (product_id, change, reason, price) VALUES (%s, %s, 'cancel', %s)",
                (product_id, quantity, price),
            )

    return f"Order #{order_id} has been cancelled."


# Accept requests only when they are addressed to this computer.
security = TransportSecuritySettings(
    allowed_hosts=["localhost:*", "127.0.0.1:*"],
    allowed_origins=["http://localhost:*", "http://127.0.0.1:*"],
)

if __name__ == "__main__":
    # 0.0.0.0 lets requests from outside the container reach the server
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",
        port=8000,
        transport_security=security,
    )
