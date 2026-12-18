"""Glue between the browser page and the calculation core.

Everything here is plain Python with no browser or Pyodide imports, so the same
functions run in the desktop venv (tests) and inside Pyodide (web/worker.js).
Units: the page sends SI metres like a project file; the payloads returned are
JSON-safe dictionaries.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict
from typing import Any

from calc import calculate_bars, inset_polygon
from cli import case1_inputs
from model import CalculationResult, Mesh, Slab
from project_io import PROJECT_VERSION, parse_project
from shapes import template_points


def _area(points: list[tuple[float, float]]) -> float:
    total = 0.0
    for i, (x0, y0) in enumerate(points):
        x1, y1 = points[(i + 1) % len(points)]
        total += x0 * y1 - x1 * y0
    return abs(total) / 2.0


def slab_payload(slab: Slab) -> dict:
    """Slab plus the reduced top outline the plan/3D edges are drawn from."""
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


def _mesh_payload(mesh: Mesh, subtotal_span: float) -> dict:
    return {
        "direction": mesh.direction,
        "bar_type_name": mesh.bar_type.name,
        "diameter_mm": mesh.bar_type.diameter_mm,
        "spacing_m": subtotal_span,
        "layer_side": mesh.layer_side,
        "layer_index": mesh.layer_index,
        "colour": mesh.colour or mesh.bar_type.colour,
    }


def result_payload(slab: Slab, meshes: list[Mesh],
                   result: CalculationResult) -> dict:
    """The page's whole model of the take-off."""
    area = _area(slab.points_m)
    return {
        "slab": slab_payload(slab),
        "meshes": [_mesh_payload(mesh, result.subtotals[i].effective_spacing_m)
                   for i, mesh in enumerate(meshes)],
        "instances": [
            {
                "mesh_index": inst.mesh_index,
                "mark": inst.mark,
                "direction": inst.direction,
                "colour": meshes[inst.mesh_index].colour or inst.bar_type.colour,
                "polyline_m": [list(p) for p in inst.polyline_m],
                "centreline_m": [list(p) for p in inst.centreline_m],
                "z_m": inst.z_m,
                "cutting_length_m": inst.cutting_length_m,
                "weight_kg": inst.weight_kg,
            }
            for inst in result.instances
        ],
        "subtotals": [
            {
                "mesh_index": sub.mesh_index,
                "bar_count": sub.bar_count,
                "total_length_m": sub.total_length_m,
                "total_weight_kg": sub.total_weight_kg,
                "effective_spacing_m": sub.effective_spacing_m,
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
        "reinforcement_ratio_kg_m2": (result.grand_total_weight_kg / area) if area else 0.0,
    }


# ----------------------------------------------------------------- commands

def cmd_default() -> dict:
    """The Case-1 sample the page opens with."""
    slab, meshes = case1_inputs()
    return result_payload(slab, meshes, calculate_bars(slab, meshes))


def cmd_calc(payload: dict) -> dict:
    """Recalculate from a project payload (project_io v1-v7 or bare {slab, meshes})."""
    if "version" not in payload:
        payload = {**payload, "version": PROJECT_VERSION}
    slab, meshes = parse_project(payload)
    return result_payload(slab, meshes, calculate_bars(slab, meshes))


def cmd_save(payload: dict) -> str:
    """Normalise a payload into project-file JSON (the browser downloads it)."""
    if "version" not in payload:
        payload = {**payload, "version": PROJECT_VERSION}
    slab, meshes = parse_project(payload)
    return json.dumps({
        "version": PROJECT_VERSION,
        "slab": {
            "points_m": [list(p) for p in slab.points_m],
            "thickness_m": slab.thickness_m,
            "cover_bottom_m": slab.cover_bottom_m,
            "cover_top_m": slab.cover_top_m,
            "slope_run_m": slab.slope_run_m,
            "slope_start_m": slab.slope_start_m,
        },
        "meshes": [asdict(mesh) for mesh in meshes],
    }, indent=2)


def cmd_csv(payload: dict) -> str:
    """Schedule as CSV text (same columns as export.write_csv)."""
    data = cmd_calc(payload)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Mark", "Bar", "Diameter (mm)", "Cut length (m)", "Quantity",
                     "Total length (m)", "Total weight (kg)"])
    for row in data["rows"]:
        writer.writerow([row["mark"], row["bar_type_name"], f"{row['diameter_mm']:.0f}",
                         f"{row['cutting_length_m']:.3f}", row["quantity"],
                         f"{row['total_length_m']:.3f}", f"{row['total_weight_kg']:.2f}"])
    writer.writerow([])
    writer.writerow(["Grand total length (m)", f"{data['grand_total_length_m']:.3f}"])
    writer.writerow(["Grand total weight (kg)", f"{data['grand_total_weight_kg']:.2f}"])
    writer.writerow(["Slab area (m2)", f"{data['slab']['area_m2']:.2f}"])
    writer.writerow(["Reinforcement ratio (kg/m2)",
                     f"{data['reinforcement_ratio_kg_m2']:.2f}"])
    return buffer.getvalue()


def cmd_xlsx(payload: dict) -> list[int]:
    """Schedule as .xlsx bytes (openpyxl; the worker installs it with micropip).

    Returns a list of ints because Pyodide hands byte buffers to JS most
    reliably as Uint8Array-compatible sequences.
    """
    from export import write_xlsx  # openpyxl is only needed for this command

    if "version" not in payload:
        payload = {**payload, "version": PROJECT_VERSION}
    slab, meshes = parse_project(payload)
    result = calculate_bars(slab, meshes)
    path = "/tmp/bar-calc-schedule.xlsx"  # Pyodide MEMFS
    try:
        write_xlsx(path, result, meshes)
        with open(path, "rb") as handle:
            return list(handle.read())
    except OSError as exc:
        raise RuntimeError(f"could not build the workbook: {exc}") from exc


def cmd_ifc(name: str, data: bytes) -> dict:
    """Import an IFC slab footprint (pure Python, no ifcopenshell)."""
    from ifc_lite import import_slabs_lite

    slabs = import_slabs_lite(name, data)
    return {
        "slabs": [{"name": slab_name, "slab": slab_payload(slab)}
                  for slab_name, slab in slabs],
    }


def cmd_template(kind: str, dims: dict[str, float]) -> dict:
    """Template outline for the page's Template dialog (SI metres)."""
    return {"points": [list(p) for p in template_points(kind, dims)]}


COMMANDS = {
    "default": cmd_default,
    "calc": cmd_calc,
    "save": cmd_save,
    "csv": cmd_csv,
    "xlsx": cmd_xlsx,
    "ifc": cmd_ifc,
    "template": cmd_template,
}


def handle(command: str, args: dict[str, Any] | None = None) -> Any:
    """Single entry point for the browser worker."""
    return COMMANDS[command](**(_args_for(command, args or {})))


def handle_json(command: str, args_json: str) -> str:
    """JSON in, JSON out: the browser's bridge.

    Going through JSON avoids Pyodide's JsNull/JsProxy types leaking into the
    Python code (a JS null is not Python None under proxy conversion).
    """
    args = json.loads(args_json) if args_json else {}
    return json.dumps(handle(command, args))


def _args_for(command: str, args: dict[str, Any]) -> dict[str, Any]:
    if command in ("calc", "save", "csv", "xlsx"):
        return {"payload": args["payload"]}
    if command == "template":
        return {"kind": args["kind"], "dims": args["dims"]}
    if command == "ifc":
        data = args["data"]
        return {"name": args["name"],
                "data": bytes(data) if not isinstance(data, (bytes, bytearray)) else data}
    return {}
