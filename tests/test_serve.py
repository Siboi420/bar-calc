"""Browser front end: the HTTP API that serves the take-off to web/.

The page itself (web/app.js) is not exercised here — these cover the contract
it relies on: the default project, a project round-trip through /api/calc, and
a rejected payload.
"""
from __future__ import annotations

import http.client
import json
import threading

import pytest

from serve import make_server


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


def _request(port: int, method: str, path: str,
             payload: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body else {}
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    data = json.loads(response.read())
    conn.close()
    return response.status, data


def test_default_takeoff_matches_case1(port: int) -> None:
    """The page's sample must be the Case-1 acceptance take-off."""
    status, data = _request(port, "GET", "/api/default")
    assert status == 200
    assert data["grand_total_length_m"] == pytest.approx(318.650, abs=1e-3)
    assert data["grand_total_weight_kg"] == pytest.approx(196.46, abs=1e-2)
    assert data["slab"]["area_m2"] == pytest.approx(24.0)
    assert len(data["instances"]) == 67
    # 3D/plan payload: every bar carries its drawing polyline and a colour.
    for inst in data["instances"]:
        assert len(inst["polyline_m"]) >= 2
        assert inst["colour"].startswith("#")


def test_sloped_project_round_trips(port: int) -> None:
    """A project payload (project_io shape) returns the reduced top outline
    the plan and 3D edges are drawn from."""
    payload = {
        "version": 7,
        "slab": {"points_m": [[0, 0], [6, 0], [6, 4], [0, 4]],
                 "thickness_m": 0.30, "cover_bottom_m": 0.05,
                 "cover_top_m": 0.025, "slope_run_m": 0.6,
                 "slope_start_m": None},
        "meshes": [{"direction": "X", "spacing_m": 0.150, "layer_side": "top",
                    "bar_type": {"name": "D10", "diameter_mm": 10.0}}],
    }
    status, data = _request(port, "POST", "/api/calc", payload)
    assert status == 200
    top = [[pytest.approx(p[0]), pytest.approx(p[1])] for p in data["slab"]["top_points"]]
    assert top == [[0.6, 0.6], [5.4, 0.6], [5.4, 3.4], [0.6, 3.4]]
    assert data["grand_total_length_m"] > 0.0


def test_bad_payload_is_a_400(port: int) -> None:
    status, data = _request(port, "POST", "/api/calc",
                            {"version": 7, "slab": {}, "meshes": []})
    assert status == 400
    assert data["error"]
