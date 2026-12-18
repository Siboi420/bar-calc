"""Browser front end: serve the web UI and the take-off over HTTP.

The calculation core stays Python (calc.py) — this exposes it as JSON so the
page in web/ can draw the plan (Canvas2D) and the 3D scene (WebGPU). No new
dependencies: stdlib http.server + the existing modules.

Run with:  .venv/bin/python serve.py   then open http://127.0.0.1:8000
"""
from __future__ import annotations

import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from calc import calculate_bars, inset_polygon
from cli import case1_inputs
from model import CalculationResult, Mesh, Slab
from project_io import parse_project

WEB_DIR = Path(__file__).parent / "web"
BAR_RADIUS_FACTOR = 0.5  # tubes are drawn at db/2


def _slab_json(slab: Slab) -> dict:
    """Slab plus the reduced top outline the 3D/plan edges need."""
    top = (inset_polygon(slab.points_m, slab.slope_run_m)
           if slab.slope_run_m else list(slab.points_m))
    return {
        "points": [list(p) for p in slab.points_m],
        "top_points": [list(p) for p in top],
        "thickness_m": slab.thickness_m,
        "cover_bottom_m": slab.cover_bottom_m,
        "cover_top_m": slab.cover_top_m,
        "slope_run_m": slab.slope_run_m,
        "slope_start_m": slab.slope_start_m,
        "area_m2": _area(slab.points_m),
    }


def _area(points: list[tuple[float, float]]) -> float:
    """Shoelace area (the page only needs it as a number)."""
    total = 0.0
    for i, (x0, y0) in enumerate(points):
        x1, y1 = points[(i + 1) % len(points)]
        total += x0 * y1 - x1 * y0
    return abs(total) / 2.0


def _result_json(slab: Slab, meshes: list[Mesh], result: CalculationResult) -> dict:
    instances = [
        {
            "mesh_index": inst.mesh_index,
            "mark": inst.mark,
            "direction": inst.direction,
            "colour": meshes[inst.mesh_index].colour or inst.bar_type.colour,
            "radius_m": inst.bar_type.diameter_mm / 2000.0 * 2 * BAR_RADIUS_FACTOR,
            "polyline_m": [list(p) for p in inst.polyline_m],
            "cutting_length_m": inst.cutting_length_m,
            "weight_kg": inst.weight_kg,
        }
        for inst in result.instances
    ]
    return {
        "slab": _slab_json(slab),
        "meshes": [
            {
                "direction": mesh.direction,
                "bar_type_name": mesh.bar_type.name,
                "spacing_m": result.subtotals[i].effective_spacing_m,
                "layer_side": mesh.layer_side,
                "colour": mesh.colour or mesh.bar_type.colour,
            }
            for i, mesh in enumerate(meshes)
        ],
        "instances": instances,
        "subtotals": [
            {
                "mesh_index": sub.mesh_index,
                "bar_count": sub.bar_count,
                "total_length_m": sub.total_length_m,
                "total_weight_kg": sub.total_weight_kg,
            }
            for sub in result.subtotals
        ],
        "rows": [
            {
                "mark": row.mark,
                "bar_type_name": row.bar_type_name,
                "diameter_mm": row.diameter_mm,
                "cutting_length_m": row.cutting_length_m,
                "quantity": row.quantity,
                "total_length_m": row.total_length_m,
                "total_weight_kg": row.total_weight_kg,
            }
            for row in result.rows
        ],
        "grand_total_length_m": result.grand_total_length_m,
        "grand_total_weight_kg": result.grand_total_weight_kg,
        "reinforcement_ratio_kg_m2": (
            result.grand_total_weight_kg / _area(slab.points_m)
            if _area(slab.points_m) else 0.0
        ),
    }





class Handler(SimpleHTTPRequestHandler):
    """Static files from web/ plus the two JSON endpoints."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self) -> None:
        # the page is a local tool: no stale caches while iterating
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path.split("?")[0] == "/api/default":
            slab, meshes = case1_inputs()
            self._send_json(_result_json(slab, meshes, calculate_bars(slab, meshes)))
            return
        super().do_GET()

    def do_POST(self) -> None:
        if self.path.split("?")[0] != "/api/calc":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if "version" not in payload:  # bare {slab, meshes} is accepted too
                payload = {**payload, "version": 7}
            slab, meshes = parse_project(payload)
            result = calculate_bars(slab, meshes)
        except (ValueError, RuntimeError, KeyError, OSError) as exc:
            self._send_json({"error": str(exc)}, status=400)
            return
        self._send_json(_result_json(slab, meshes, result))


def make_server(port: int = 8000, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    server = make_server()
    host, port = server.server_address[:2]
    print(f"bar-calc web: http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
