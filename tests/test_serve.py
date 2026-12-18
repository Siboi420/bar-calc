"""The static server behind the browser app (serve.py).

The page runs the calculation itself (Pyodide), so the server only has to
serve web/ and hand out the Python core modules — these tests pin that
contract, including the module list the worker fetches.
"""
from __future__ import annotations

import http.client
import threading

import pytest

import serve
from serve import CORE_MODULES, make_server


@pytest.fixture()
def port():
    server = make_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _get(port: int, path: str) -> tuple[int, bytes, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path)
    response = conn.getresponse()
    body = response.read()
    content_type = response.getheader("Content-Type") or ""
    conn.close()
    return response.status, body, content_type


def test_page_and_scripts_are_served(port: int) -> None:
    for path in ("/", "/app.js", "/scene3d.js", "/worker.js", "/index.html"):
        status, body, _ = _get(port, path)
        assert status == 200, path
        assert body


def test_every_core_module_reaches_the_browser(port: int) -> None:
    """A missing module here breaks the worker at import time."""
    for module in CORE_MODULES:
        status, body, content_type = _get(port, f"/core/{module}")
        assert status == 200, module
        assert content_type.startswith("text/plain")
        assert body == (serve.ROOT / module).read_bytes()


def test_core_route_refuses_anything_else(port: int) -> None:
    """Only the whitelisted modules: no reading arbitrary files."""
    for path in ("/core/../serve.py", "/core/pytest.ini", "/core/cli"):
        status, _, _ = _get(port, path)
        assert status == 404, path
