# Shop MCP Server (customer-facing)

An MCP server that lets a **customer's** AI assistant browse products, place orders, track them and cancel them. Each customer can reach only their own orders.

It is the customer-facing partner of `store-mcp` (the owner and staff server). Both use **the same PostgreSQL database**, so stock stays in step: an online order reduces the stock the owner sees.

**Stack:** Python 3.12, official MCP Python SDK (Streamable HTTP), PostgreSQL, Docker Compose, pytest.

## Tools

| Tool | What it does |
|---|---|
| `search_products` | Find products by name and price, and see if they are available |
| `place_order` | Order products. Shows a summary first and orders only with `confirm=true` |
| `list_my_orders` | The customer's recent orders |
| `track_order` | Status and items of one order |
| `cancel_order` | Cancel an order while it is still `placed`. Needs `confirm=true` |

Reports, adding products and prices are **not** available here. They exist only in `store-mcp`.

## Design choices

- **Identity comes from the token.** Each token belongs to one customer. No tool takes a customer id, so the AI cannot ask for someone else's data. Only token hashes are stored.
- **Someone else's order looks like a missing order**, so order numbers cannot be probed.
- **Stock is reserved when the order is placed** and returned on cancel, with a single SQL statement for the check, so two orders cannot take the last item. Orders are all-or-nothing.
- **Confirmation step** before placing or cancelling.
- **Limited database user** (`shop_app`): it can read products, change only their quantity, add stock history and manage its own order tables. It cannot change prices or read the owner's history. A test checks this.
- Shoppers see "in stock" or "only 3 left", not exact counts.

## Run it

You need Docker, and `store-mcp` running first (it provides the database).

```bash
cp .env.example .env        # fill in the values; use `openssl rand -hex 24` for tokens
docker compose run --rm --build setup    # once: tables, limited user, sample customers and orders
docker compose up --build -d             # server at http://localhost:8002/mcp
```

`DB_ADMIN_PASSWORD` is the `DB_PASSWORD` from `store-mcp/.env`. It is used only by the setup step.

## Connect a client

```json
{
  "mcpServers": {
    "shop": {
      "type": "http",
      "url": "http://localhost:8002/mcp",
      "headers": { "Authorization": "Bearer ASHA_TOKEN" }
    }
  }
}
```

Use `ASHA_TOKEN` or `RAVI_TOKEN` from `.env`, to act as that customer.

## Tests

```bash
docker compose run --rm --build tests
```

They use a separate `shop_test` database and cover ordering, cancelling, simultaneous orders, customer privacy and the database user's rights.

## Limitations

Fixed tokens suit local use. A public shop would use OAuth, HTTPS and expiring tokens. The owner side has no tool yet to mark orders as shipped, and its sales report counts only in-person sales.
