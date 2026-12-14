import pytest
from mcp.server.mcpserver.exceptions import ToolError

import server
from conftest import ASHA, as_customer, in_threads, set_status, stock

RICE = server.OrderLine


def order(name="Rice", quantity=2, confirm=True):
    return server.place_order([RICE(name=name, quantity=quantity)], confirm=confirm)


def test_search_shows_availability_not_exact_stock():
    with as_customer(ASHA):
        result = server.search_products("")
    assert "Rice: ₹60.00 (in stock)" in result
    assert "Soap: ₹30.00 (only 5 left)" in result


def test_search_by_price():
    with as_customer(ASHA):
        assert server.search_products("", max_price=40) == "Soap: ₹30.00 (only 5 left)"


def test_preview_does_not_order_anything():
    with as_customer(ASHA):
        assert "Nothing has been ordered yet" in order(confirm=False)
        assert server.list_my_orders() == "You have no orders yet."
    assert stock("Rice") == 20


def test_confirmed_order_reduces_stock():
    with as_customer(ASHA):
        result = order("rice", 2)
        assert "Order #1 placed" in result and "Total: ₹120.00" in result
        assert "Order #1: placed" in server.list_my_orders()
    assert stock("Rice") == 18


def test_cannot_order_more_than_in_stock():
    with as_customer(ASHA):
        with pytest.raises(ToolError, match="only 5 of Soap"):
            order("Soap", 6)
        with pytest.raises(ToolError, match="do not sell"):
            order("Bananas", 1)
    assert stock("Soap") == 5


def test_order_is_all_or_nothing():
    with as_customer(ASHA):
        with pytest.raises(ToolError):
            server.place_order([RICE(name="Rice", quantity=3), RICE(name="Soap", quantity=9)], confirm=True)
        assert server.list_my_orders() == "You have no orders yet."
    assert stock("Rice") == 20


def test_two_orders_at_once_cannot_both_take_the_last_items():
    with as_customer(ASHA):
        results = in_threads(lambda: order("Soap", 5), lambda: order("Soap", 5))
    assert sorted(results) == ["ok", "refused"]
    assert stock("Soap") == 0


def test_cancel_needs_confirmation():
    with as_customer(ASHA):
        order("Rice", 2)
        assert "Nothing has been cancelled yet" in server.cancel_order(1, confirm=False)
        assert "placed" in server.track_order(1)
    assert stock("Rice") == 18


def test_cancel_returns_stock():
    with as_customer(ASHA):
        order("Rice", 2)
        assert server.cancel_order(1, confirm=True) == "Order #1 has been cancelled."
        assert "cancelled" in server.track_order(1)
    assert stock("Rice") == 20


@pytest.mark.parametrize("status", ["shipped", "delivered"])
def test_shipped_orders_cannot_be_cancelled(status):
    with as_customer(ASHA):
        order("Rice", 2)
        set_status(1, status)
        for confirm in (False, True):
            with pytest.raises(ToolError, match="can no longer be cancelled"):
                server.cancel_order(1, confirm=confirm)
    assert stock("Rice") == 18


def test_two_cancellations_at_once_return_stock_only_once():
    with as_customer(ASHA):
        order("Rice", 2)
        results = in_threads(lambda: server.cancel_order(1, confirm=True), lambda: server.cancel_order(1, confirm=True))
    assert sorted(results) == ["ok", "refused"]
    assert stock("Rice") == 20
