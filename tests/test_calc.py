"""Acceptance tests for the rebar take-off calculation (Phase 1).

Run from the project root with:  .venv/bin/python -m pytest
"""
from __future__ import annotations

from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon

from calc import calculate_bars
from model import BarType, Mesh, Slab

RECTANGLE_M = [(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)]


def _case1_inputs() -> tuple[Slab, list[Mesh]]:
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    meshes = [
        Mesh(direction="X", bar_type=d10, spacing_m=0.150),
        Mesh(direction="Y", bar_type=d10, spacing_m=0.150),
    ]
    return slab, meshes


def test_case1_rectangle_acceptance() -> None:
    """Rectangle 6.0 x 4.0 m, t=150 mm, covers 25 mm, d10 @ 150 both ways,
    no hooks/laps/extensions. Expected: 27 X bars x 5.950 m + 40 Y bars x
    3.950 m = 318.65 m; ~196.5 kg at d10 unit mass 0.6165 kg/m."""
    slab, meshes = _case1_inputs()
    result = calculate_bars(slab, meshes)

    # Unit mass of d10 computed from geometry, not hardcoded.
    assert abs(meshes[0].bar_type.unit_mass - 0.6165) < 5e-4

    x_instances = [i for i in result.instances if i.direction == "X"]
    y_instances = [i for i in result.instances if i.direction == "Y"]
    assert len(x_instances) == 27
    assert len(y_instances) == 40

    # Inner extents: 6.000 - 2*0.025 = 5.950 (X), 4.000 - 2*0.025 = 3.950 (Y).
    for inst in x_instances:
        assert abs(inst.plan_length_m - 5.950) < 1e-3
    for inst in y_instances:
        assert abs(inst.plan_length_m - 3.950) < 1e-3

    x_total = sum(i.cutting_length_m for i in x_instances)
    y_total = sum(i.cutting_length_m for i in y_instances)
    assert abs(x_total - 160.65) < 1e-3
    assert abs(y_total - 158.00) < 1e-3
    assert abs(result.grand_total_length_m - 318.65) < 1e-3
    assert abs(result.grand_total_weight_kg - 196.5) < 0.05

    # Bottom layer 0 centreline z = cover + db/2 = 0.030 m above slab bottom.
    assert all(abs(i.z_m - 0.030) < 1e-9 for i in result.instances)

    # Schedule: both directions round to distinct marks with equal quantities.
    assert len(result.rows) == 2
    assert {r.quantity for r in result.rows} == {27, 40}
    assert all(abs(r.cutting_length_m * 1000 - round(r.cutting_length_m * 1000)) < 1e-6
               for r in result.rows)


def test_case2_l_shaped_slab_clip() -> None:
    """L-shaped slab (6x4 minus a 2x2 corner), d13 @ 200 mm: at least two
    distinct bar lengths per direction and no bar outside the offset polygon."""
    points = [(0.0, 0.0), (6.0, 0.0), (6.0, 2.0), (4.0, 2.0), (4.0, 4.0), (0.0, 4.0)]
    slab = Slab(points_m=points, thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d13 = BarType(name="D13", diameter_mm=13.0)
    meshes = [
        Mesh(direction="X", bar_type=d13, spacing_m=0.200),
        Mesh(direction="Y", bar_type=d13, spacing_m=0.200),
    ]
    result = calculate_bars(slab, meshes)

    inner = Polygon(points).buffer(-0.025, join_style="mitre")

    for direction in ("X", "Y"):
        insts = [i for i in result.instances if i.direction == direction]
        assert len(insts) > 0
        lengths = {round(i.cutting_length_m, 3) for i in insts}
        assert len(lengths) >= 2, f"{direction}: expected multiple distinct lengths"
        for inst in insts:
            for (x, y) in inst.centreline_m:
                assert inner.covers(Point(x, y)), f"bar endpoint ({x}, {y}) outside offset polygon"


def test_case3_unit_mass_override_scales_linearly() -> None:
    """Custom bar with unit_mass_kg_per_m = 1.500 overrides the computed mass;
    total weight scales linearly with total cutting length."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    custom = BarType(name="D10-Custom", diameter_mm=10.0, unit_mass_kg_per_m=1.500)
    meshes = [
        Mesh(direction="X", bar_type=custom, spacing_m=0.150),
        Mesh(direction="Y", bar_type=custom, spacing_m=0.150),
    ]
    result = calculate_bars(slab, meshes)

    assert custom.unit_mass == 1.500  # override wins over geometry-derived mass
    assert abs(result.grand_total_weight_kg - 1.5 * result.grand_total_length_m) < 1e-9
    for row in result.rows:
        assert abs(row.total_weight_kg - 1.5 * row.total_length_m) < 1e-9


def test_case4_ifc_import_sample() -> None:
    """The bundled sample IFC recovers its 6 x 4 m footprint, 0.15 m thickness
    and default 25 mm covers (IFC carries no rebar cover)."""
    from ifc_import import import_slabs

    sample = Path(__file__).resolve().parents[1] / "samples" / "slab.ifc"
    results = import_slabs(str(sample))
    assert len(results) == 1
    name, slab = results[0]
    assert name == "Sample Slab"
    assert slab.points_m == [(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)]
    assert slab.thickness_m == pytest.approx(0.15)
    assert slab.cover_bottom_m == 0.025 and slab.cover_top_m == 0.025


def test_hooks_extensions_laps_and_schedule_rounding() -> None:
    """Guards the non-trivial length formulas: extensions at both ends,
    90-degree hooks (12db - 2db per end), one lap (40db), and schedule
    rounding UP to 10 mm while weights stay unrounded."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    db = 0.010
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                hook_angle_deg=90, extend_into_support_m=0.3, lap=1)
    result = calculate_bars(slab, [mesh])

    # clip 5.950 + 2*0.300 extensions + 2*(12-2)*db hooks + 1*40db lap
    expected_cut = 5.950 + 0.6 + 2 * (10 * db) + 40 * db
    assert abs(result.grand_total_length_m - expected_cut * 27) < 1e-3
    # Schedule rounds up to 10 mm; 7.150 m is already a multiple of 10 mm.
    row = result.rows[0]
    assert abs(row.cutting_length_m - expected_cut) < 1e-9
    assert abs(row.total_weight_kg - row.total_length_m * d10.unit_mass) < 1e-9

    # 180-degree hook on d8 across the X extent: n = floor((5.950-0.008)/0.200)+1 = 30
    # bars of clip length 3.950; extension is max(4*db, 65 mm) = 65 mm per end,
    # deduction 1.5*db per end -> per-bar cut = 3.950 + 2*(0.065 - 0.012).
    d8 = BarType(name="D8", diameter_mm=8.0)
    mesh180 = Mesh(direction="Y", bar_type=d8, spacing_m=0.200, hook_angle_deg=180)
    result180 = calculate_bars(slab, [mesh180])
    per_bar = 3.950 + 2 * (0.065 - 1.5 * 0.008)
    assert abs(result180.grand_total_length_m - per_bar * 30) < 1e-3
