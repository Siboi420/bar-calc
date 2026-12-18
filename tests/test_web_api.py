"""The browser bridge (web_api.py) and the built-in IFC reader (ifc_lite.py).

The page (web/app.js) calls these through Pyodide, so the numbers and shapes
asserted here are exactly what the browser shows.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import web_api
from ifc_import import import_slabs as import_with_ifcopenshell
from ifc_lite import IfcLiteError, import_slabs_lite
from model import BarType, Mesh, Slab

SAMPLE_IFC = Path(__file__).parent.parent / "samples" / "slab.ifc"
RECTANGLE_M = [(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)]


def _payload(slope_run_m: float | None = None,
             meshes: list[Mesh] | None = None) -> dict:
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025, slope_run_m=slope_run_m)
    d10 = BarType(name="D10", diameter_mm=10.0)
    return {
        "slab": {
            "points_m": [list(p) for p in slab.points_m],
            "thickness_m": slab.thickness_m,
            "cover_bottom_m": slab.cover_bottom_m,
            "cover_top_m": slab.cover_top_m,
            "slope_run_m": slope_run_m,
            "slope_start_m": None,
        },
        "meshes": [
            {"direction": mesh.direction, "spacing_m": mesh.spacing_m,
             "layer_side": mesh.layer_side, "colour": mesh.colour,
             "bar_type": {"name": mesh.bar_type.name,
                          "diameter_mm": mesh.bar_type.diameter_mm}}
            for mesh in (meshes or [
                Mesh(direction="X", bar_type=d10, spacing_m=0.150),
                Mesh(direction="Y", bar_type=d10, spacing_m=0.150),
            ])
        ],
    }


def test_default_command_is_the_case1_takeoff() -> None:
    data = json.loads(web_api.handle_json("default", ""))
    assert data["grand_total_length_m"] == pytest.approx(318.650, abs=1e-3)
    assert data["grand_total_weight_kg"] == pytest.approx(196.46, abs=1e-2)
    assert data["slab"]["area_m2"] == pytest.approx(24.0)
    assert len(data["instances"]) == 67
    # the plan and the 3D view draw from these
    for inst in data["instances"]:
        assert len(inst["polyline_m"]) >= 2
        assert inst["colour"].startswith("#")


def test_calc_through_json_keeps_null_slope() -> None:
    """A JS null must arrive as None (the proxy conversion used to break this)."""
    data = json.loads(web_api.handle_json(
        "calc", json.dumps({"payload": _payload(slope_run_m=None)})))
    assert data["slab"]["slope_run_m"] is None
    assert data["grand_total_length_m"] == pytest.approx(318.650, abs=1e-3)


def test_sloped_calc_returns_the_reduced_top_outline() -> None:
    d10 = BarType(name="D10", diameter_mm=10.0)
    top_meshes = [Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                       layer_side="top")]
    data = json.loads(web_api.handle_json(
        "calc", json.dumps({"payload": _payload(slope_run_m=0.6,
                                                meshes=top_meshes)})))
    top = [[round(x, 6), round(y, 6)] for x, y in data["slab"]["top_points"]]
    assert top == [[0.6, 0.6], [5.4, 0.6], [5.4, 3.4], [0.6, 3.4]]
    assert any(len(inst["polyline_m"]) == 4 for inst in data["instances"])


def test_save_round_trips_and_csv_lists_the_totals() -> None:
    # save returns the project file text, which is itself JSON
    saved = json.loads(json.loads(web_api.handle_json(
        "save", json.dumps({"payload": _payload()}))))
    assert saved["version"] == 7
    assert len(saved["meshes"]) == 2
    # the saved file is loadable again
    reloaded = json.loads(web_api.handle_json(
        "calc", json.dumps({"payload": {**saved, "version": 7}})))
    assert reloaded["grand_total_weight_kg"] == pytest.approx(196.46, abs=1e-2)

    csv_text = json.loads(web_api.handle_json(
        "csv", json.dumps({"payload": _payload()})))
    assert csv_text.splitlines()[0].startswith("Mark,Bar,Diameter")
    assert "318.650" in csv_text


def test_template_command_builds_the_dialog_shapes() -> None:
    square = json.loads(web_api.handle_json(
        "template", json.dumps({"kind": "Square", "dims": {"b": 2.0}})))
    assert [[round(c, 6) for c in p] for p in square["points"]] == [
        [-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]]
    circle = json.loads(web_api.handle_json(
        "template", json.dumps({"kind": "Circle", "dims": {"d": 2.0}})))
    assert len(circle["points"]) >= 24


def test_ifc_lite_matches_ifcopenshell_on_the_sample() -> None:
    """The browser has no ifcopenshell: the built-in reader must agree with it."""
    reference = import_with_ifcopenshell(str(SAMPLE_IFC))
    mine = import_slabs_lite(SAMPLE_IFC.name, SAMPLE_IFC.read_bytes())
    assert [name for name, _ in reference] == [name for name, _ in mine]
    ref_points = sorted((round(x, 4), round(y, 4)) for x, y in reference[0][1].points_m)
    my_points = sorted((round(x, 4), round(y, 4)) for x, y in mine[0][1].points_m)
    assert my_points == ref_points
    assert mine[0][1].thickness_m == pytest.approx(reference[0][1].thickness_m)


def test_ifc_command_payload_shape() -> None:
    data = json.loads(web_api.handle_json("ifc", json.dumps({
        "name": SAMPLE_IFC.name,
        "data": list(SAMPLE_IFC.read_bytes()),
    })))
    assert len(data["slabs"]) == 1
    assert data["slabs"][0]["slab"]["thickness_m"] == pytest.approx(0.15)


def test_ifc_lite_refuses_a_file_without_slabs() -> None:
    with pytest.raises(IfcLiteError, match="no IfcSlab"):
        import_slabs_lite("empty.ifc", b"ISO-10303-21;\nDATA;\nENDSEC;\n")
