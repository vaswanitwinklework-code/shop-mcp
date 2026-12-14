import psycopg
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import server
from conftest import ASHA, RAVI, as_customer, stock


def place_for(customer_id):
    with as_customer(customer_id):
        server.place_order([server.OrderLine(name="Rice", quantity=2)], confirm=True)


def test_customers_see_only_their_own_orders():
    place_for(ASHA)  # order #1
    place_for(RAVI)  # order #2
    with as_customer(ASHA):
        assert server.list_my_orders().count("Order #") == 1
        assert "Order #1" in server.list_my_orders()
    with as_customer(RAVI):
        assert "Order #2" in server.list_my_orders()
        assert "Order #1" not in server.list_my_orders()


def test_someone_elses_order_looks_like_a_missing_order():
    place_for(ASHA)  # order #1
    with as_customer(RAVI):
        other = server.track_order(1)
        missing = server.track_order(999)
    assert other == "No order #1 found on your account."
    assert other.replace("#1", "#999") == missing


def test_cannot_cancel_someone_elses_order():
    place_for(ASHA)  # order #1
    with as_customer(RAVI):
        for confirm in (False, True):
            with pytest.raises(ToolError, match="No order #1 found"):
                server.cancel_order(1, confirm=confirm)
    with as_customer(ASHA):
        assert "placed" in server.track_order(1)
    assert stock("Rice") == 18


def test_tools_refuse_requests_without_a_customer():
    with pytest.raises(ToolError, match="log in"):
        server.list_my_orders()


def test_database_user_has_only_the_rights_it_needs():
    with server.connect() as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("UPDATE products SET price = 1")
    with server.connect() as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM stock_changes")
    with server.connect() as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("DELETE FROM orders")
