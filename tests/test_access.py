import pytest
from starlette.testclient import TestClient

import server

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}


@pytest.mark.parametrize(
    "token, status",
    [(None, 401), ("wrong-token", 401), ("token-asha", 200), ("token-ravi", 200)],
)
def test_login_over_http(token, status):
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    app = server.mcp.streamable_http_app(transport_security=server.security)
    with TestClient(app, base_url="http://localhost:8000") as client:
        assert client.post("/mcp", json=INITIALIZE, headers=headers).status_code == status
