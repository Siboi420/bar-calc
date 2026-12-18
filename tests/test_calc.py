"""Acceptance tests for the rebar take-off calculation (Phase 1).

Run from the project root with:  .venv/bin/python -m pytest
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon

from calc import _slope_contour_bars, calculate_bars, inset_polygon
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


def test_count_mode_positions_and_effective_spacing() -> None:
    """n_bars wins over spacing_m: 6x4 slab, X bars, 25 rows across the
    3.95 m inner Y extent -> derived spacing 158 mm, equal edge gaps."""
    slab, meshes = _case1_inputs()
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type,
                spacing_m=0.150, n_bars=25)
    result = calculate_bars(slab, [mesh])

    x_instances = [i for i in result.instances if i.direction == "X"]
    assert len(x_instances) == 25
    for inst in x_instances:
        assert abs(inst.plan_length_m - 5.950) < 1e-3

    sub = result.subtotals[0]
    assert sub.bar_count == 25
    assert abs(sub.effective_spacing_m - 3.950 / 25) < 1e-12

    # Rows centred: both edge gaps equal the derived spacing / 2, and the
    # spacing between consecutive rows is the derived one.
    ys = sorted(inst.centreline_m[0][1] for inst in x_instances)
    gap = ys[0] - 0.025
    assert abs(gap - 3.950 / 50) < 1e-9
    assert abs((4.0 - 0.025) - ys[-1] - gap) < 1e-9
    for a, b in itertools.pairwise(ys):
        assert abs(b - a - 3.950 / 25) < 1e-9


def test_n_bars_must_be_positive() -> None:
    d10 = BarType(name="D10", diameter_mm=10.0)
    with pytest.raises(ValueError, match="n_bars"):
        Mesh(direction="X", bar_type=d10, spacing_m=0.150, n_bars=0)


def test_custom_hook_length_overrides_formula() -> None:
    """hook_length_m wins over the angle formula (no 65 mm floor); the bend
    deduction still applies to the cut length, and the 3D leg draws at the
    custom length."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    db = 0.010
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                hook_angle_deg=90, hook_length_m=0.050)
    result = calculate_bars(slab, [mesh])

    per_bar = 5.950 + 2 * (0.050 - 2 * db)
    assert abs(result.grand_total_length_m - per_bar * 27) < 1e-3
    inst = result.instances[0]
    assert abs(inst.polyline_m[0][2] - inst.z_m - 0.050) < 1e-9


def test_custom_hook_length_no_floor_for_180() -> None:
    """A custom 180° leg below the 65 mm formula floor overrides it."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d8 = BarType(name="D8", diameter_mm=8.0)
    mesh = Mesh(direction="X", bar_type=d8, spacing_m=0.200,
                hook_angle_deg=180, hook_length_m=0.030)
    result = calculate_bars(slab, [mesh])

    per_bar = 5.950 + 2 * (0.030 - 1.5 * 0.008)
    # X bars are spaced across the Y extent: floor((3.950 - 0.008)/0.200) + 1 = 20
    assert abs(result.grand_total_length_m - per_bar * 20) < 1e-3


def test_hook_length_must_be_positive() -> None:
    d10 = BarType(name="D10", diameter_mm=10.0)
    with pytest.raises(ValueError, match="hook_length_m"):
        Mesh(direction="X", bar_type=d10, spacing_m=0.150, hook_length_m=0.0)


def test_second_bend_cut_length_and_polyline() -> None:
    """A second bend at the hook-leg end adds (leg - bend deduction) per end
    like the first hook, and the drawing polyline gains two more points."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    db = 0.010
    # 90° hook + 90° second bend, both at formula length: per end each adds
    # (12db - 2db) = 0.100 m -> per bar 5.950 + 4 × 0.100.
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                hook_angle_deg=90, bend2_angle_deg=90)
    result = calculate_bars(slab, [mesh])
    per_bar = 5.950 + 4 * (12 * db - 2 * db)
    assert abs(result.grand_total_length_m - per_bar * 27) < 1e-3

    inst = result.instances[0]
    poly = inst.polyline_m
    assert len(poly) == 6
    # Second-bend points sit straight above the hook-leg ends (both 90°, bottom).
    assert abs(poly[0][2] - poly[1][2] - 12 * db) < 1e-9
    assert abs(poly[0][0] - poly[1][0]) < 1e-12
    assert abs(poly[5][2] - poly[4][2] - 12 * db) < 1e-9


def test_second_bend_custom_length() -> None:
    """bend2_length_m overrides the second bend's formula leg; the bend
    deduction still applies."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    db = 0.010
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                hook_angle_deg=90, bend2_angle_deg=90, bend2_length_m=0.030)
    result = calculate_bars(slab, [mesh])
    per_bar = 5.950 + 2 * (12 * db - 2 * db) + 2 * (0.030 - 2 * db)
    assert abs(result.grand_total_length_m - per_bar * 27) < 1e-3


def test_second_bend_validation() -> None:
    d10 = BarType(name="D10", diameter_mm=10.0)
    with pytest.raises(ValueError, match="bend2_angle_deg"):
        Mesh(direction="X", bar_type=d10, spacing_m=0.150, bend2_angle_deg=90)
    with pytest.raises(ValueError, match="bend2_length_m"):
        Mesh(direction="X", bar_type=d10, spacing_m=0.150,
             hook_angle_deg=90, bend2_angle_deg=90, bend2_length_m=0.0)


def test_hook_polyline_90_deg_bottom() -> None:
    """90° hook on a bottom mesh: the drawing polyline is hook leg -> A -> B
    -> hook leg, with vertical legs of 12 db pointing +z."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    db = 0.010
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150, hook_angle_deg=90)
    result = calculate_bars(slab, [mesh])

    for inst in result.instances:
        poly = inst.polyline_m
        assert len(poly) == 4
        (hax, hay, haz), (ax, ay, az), (bx, by, bz), (hbx, hby, hbz) = poly
        # Legs vertical (cos 90° = 0) and +z on a bottom mesh, length 12 db.
        assert abs(hax - ax) < 1e-12 and abs(hay - ay) < 1e-12
        assert abs(hbx - bx) < 1e-12 and abs(hby - by) < 1e-12
        assert abs(haz - az - 12 * db) < 1e-9
        assert abs(hbz - bz - 12 * db) < 1e-9
        # Bar ends stay at the true layer height.
        assert abs(az - inst.z_m) < 1e-12 and abs(bz - inst.z_m) < 1e-12


def test_hook_polyline_180_deg_offset() -> None:
    """180° hooks: return legs fold back over the bar (leg = max(4db,
    65 mm)), offset by 1 db in z — +z for bottom meshes, -z for top."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d8 = BarType(name="D8", diameter_mm=8.0)
    db = 0.008
    leg = max(4 * db, 0.065)
    for side, s_z in (("bottom", 1.0), ("top", -1.0)):
        mesh = Mesh(direction="X", bar_type=d8, spacing_m=0.200,
                    hook_angle_deg=180, layer_side=side)
        result = calculate_bars(slab, [mesh])
        for inst in result.instances:
            poly = inst.polyline_m
            assert len(poly) == 4
            (ax, _), (bx, _) = inst.centreline_m
            hook_a, _, _, hook_b = poly
            # Return legs fold back over the bar: +leg at end A (outward -X),
            # -leg at end B, both offset s_z * db in z.
            assert abs(hook_a[0] - (ax + leg)) < 1e-9
            assert abs(hook_b[0] - (bx - leg)) < 1e-9
            assert abs(hook_a[2] - (inst.z_m + s_z * db)) < 1e-9
            assert abs(hook_b[2] - (inst.z_m + s_z * db)) < 1e-9


def test_layer_index_shared_across_faces() -> None:
    """Shared numbering: bottom layers count up from the bottom cover;
    top layers continue after them and count down from the top cover, so
    the first top layer (max bottom layer + 1) sits on the top cover."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
                cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    bottom = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                  layer_side="bottom", layer_index=0)
    top_first = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                     layer_side="top", layer_index=1)   # offset = 1
    top_below = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                     layer_side="top", layer_index=0)   # below the offset
    result = calculate_bars(slab, [bottom, top_first, top_below])
    by_mesh = {}
    for inst in result.instances:
        by_mesh.setdefault(inst.mesh_index, inst.z_m)
    # Bottom layer 0: bottom cover line (25 + 5 = 30 mm).
    assert abs(by_mesh[0] - 0.030) < 1e-12
    # Top layer 1 (= offset): top cover line (150 - 25 - 5 = 120 mm).
    assert abs(by_mesh[1] - 0.120) < 1e-12
    # Top layer 0 < offset: one db above the top cover line.
    assert abs(by_mesh[2] - 0.130) < 1e-12


# ------------------------------------------------------ sloped footings

def test_inset_polygon_preserves_vertices() -> None:
    """Mitre inset keeps the vertex count and order; a rectangle insets to a
    concentric smaller rectangle, a triangle keeps its apex direction."""
    top = inset_polygon([(0.0, 0.0), (0.0, 2.0), (6.0, 2.0), (6.0, 0.0)], 0.5)
    assert [c for pt in top for c in pt] == pytest.approx(
        [0.5, 0.5, 5.5, 0.5, 5.5, 1.5, 0.5, 1.5])
    tri = inset_polygon([(0.0, 0.0), (2.0, 0.0), (1.0, 2.0)], 0.3)
    assert len(tri) == 3
    assert [c for pt in tri for c in pt] == pytest.approx(
        [0.4854101966249684, 0.3, 1.5145898033750316, 0.3, 1.0, 1.3291796067500632])


def test_inset_polygon_run_too_large_raises() -> None:
    with pytest.raises(ValueError):
        inset_polygon(RECTANGLE_M, 5.0)   # wider than half the outline


def test_slab_slope_run_validation() -> None:
    with pytest.raises(ValueError):
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.15,
             cover_bottom_m=0.025, cover_top_m=0.025, slope_run_m=-0.1)


def test_sloped_slab_top_reinforcement_on_reduced_face() -> None:
    """Sloped footing: the top face is the outline inset by slope_run_m, so
    top-layer bars sit on the reduced outline at the top cover and WRAP DOWN
    the sloped face to the bottom of the slope."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
                cover_bottom_m=0.05, cover_top_m=0.025, slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    top = calculate_bars(
        slab, [Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                    layer_side="top")])
    bottom = calculate_bars(
        slab, [Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                    layer_side="bottom")])
    # Top face x span = 6.0 - 2*(0.6 + 0.025) = 4.75 m; z = 0.30 - 0.025 - db/2.
    # Each wrap leg runs from the top-face edge (x 0.625 / 5.375, z 0.27)
    # PARALLEL to the sloped face down to the slope bottom (z 0): plan travel
    # z*run/delta_t = 0.54, so length hypot(0.54, 0.27) per end.
    travel_m, leg_m = 0.54, math.hypot(0.54, 0.27)
    footprint = Polygon(RECTANGLE_M)
    # The top mesh also grows contour bars on the sloped face; the wrapped
    # bars are the ones whose centreline spans the full top-face chord.
    def is_wrapped(inst):
        return (abs(inst.centreline_m[0][0] - 0.625) < 1e-9
                and abs(inst.centreline_m[1][0] - 5.375) < 1e-9)
    wrapped = [i for i in top.instances if is_wrapped(i)]
    contours = [i for i in top.instances if not is_wrapped(i)]
    assert len(wrapped) > 0 and len(contours) > 0
    for inst in wrapped:
        assert abs(inst.plan_length_m - (4.75 + 2.0 * leg_m)) < 1e-3
        assert abs(inst.z_m - 0.27) < 1e-9
        # The centreline stays the flat reduced-face segment; the wrap lives
        # in the polyline only: leg ends at the slope bottom, one cover in.
        assert abs(inst.centreline_m[0][0] - 0.625) < 1e-9
        assert abs(inst.centreline_m[1][0] - 5.375) < 1e-9
        poly = inst.polyline_m
        assert len(poly) == 4  # plain wrap: [a, seg_start, seg_end, b]
        assert abs(poly[0][0] - (0.625 - travel_m)) < 1e-9
        assert abs(poly[-1][0] - (5.375 + travel_m)) < 1e-9
        for x, y, z in (poly[0], poly[-1]):
            assert footprint.contains(Point(x, y))  # inside, never at the corner
            assert abs(z) < 1e-9
    # Bottom face keeps the full outline minus bottom cover: 6.0 - 2*0.05,
    # and bottom bars do not wrap.
    assert abs(bottom.instances[0].plan_length_m - 5.9) < 1e-9
    assert len(bottom.instances[0].polyline_m) == 2


def test_slab_slope_start_validation() -> None:
    with pytest.raises(ValueError, match="slope_start_m must be >= 0"):
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
             cover_bottom_m=0.025, cover_top_m=0.025,
             slope_run_m=0.1, slope_start_m=-0.1)
    with pytest.raises(ValueError, match="requires slope_run_m"):
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
             cover_bottom_m=0.025, cover_top_m=0.025, slope_start_m=0.1)
    with pytest.raises(ValueError, match="below thickness_m"):
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
             cover_bottom_m=0.025, cover_top_m=0.025,
             slope_run_m=0.1, slope_start_m=0.30)


def test_slope_start_wraps_to_slope_bottom() -> None:
    """A straight bottom band changes the concrete shape only: the bottom mesh
    is untouched and the top mesh keeps its reduced-face centrelines and z,
    but the wrap legs now stop at the slope bottom (z = slope_start_m) instead
    of the slab bottom, so the top lengths differ."""
    d10 = BarType(name="D10", diameter_mm=10.0)
    meshes = [Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top"),
              Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="bottom")]
    points = list(RECTANGLE_M)
    full = calculate_bars(
        Slab(points_m=points, thickness_m=0.30, cover_bottom_m=0.05,
             cover_top_m=0.025, slope_run_m=0.6), meshes)
    partial = calculate_bars(
        Slab(points_m=points, thickness_m=0.30, cover_bottom_m=0.05,
             cover_top_m=0.025, slope_run_m=0.6, slope_start_m=0.2), meshes)
    # Bottom mesh: identical totals (it never wraps).
    fb = [i for i in full.instances if i.mesh_index == 1]
    pb = [i for i in partial.instances if i.mesh_index == 1]
    assert sum(i.cutting_length_m for i in fb) == pytest.approx(
        sum(i.cutting_length_m for i in pb))
    # Top mesh: same centrelines and z; only the leg ends move (z 0 -> 0.2).
    # Contour bars are excluded: the wrapped bars' centreline spans 0.625..5.375.
    def is_wrapped(inst):
        return (inst.mesh_index == 0
                and abs(inst.centreline_m[0][0] - 0.625) < 1e-9
                and abs(inst.centreline_m[1][0] - 5.375) < 1e-9)
    ft = [i for i in full.instances if is_wrapped(i)]
    pt = [i for i in partial.instances if is_wrapped(i)]
    assert len(ft) == len(pt) and len(ft) > 0
    for f, p in zip(ft, pt, strict=True):
        assert f.centreline_m == p.centreline_m
        assert f.z_m == pytest.approx(p.z_m)
    # z = 0.30 - 0.025 - db/2 + db = 0.28: with a bottom mesh present the top
    # mesh is layer 0, one db ABOVE the top cover line (shared layer numbering).
    # Legs run parallel to the sloped face: plan travel = z*run/delta_t.
    leg_full = math.hypot(0.28 * 2.0, 0.28)
    leg_partial = math.hypot(0.08 * 6.0, 0.08)  # delta_t 0.1, run 0.6
    assert sum(i.cutting_length_m for i in ft) == pytest.approx(
        len(ft) * (4.75 + 2.0 * leg_full))
    assert sum(i.cutting_length_m for i in pt) == pytest.approx(
        len(pt) * (4.75 + 2.0 * leg_partial))
    # Partial-slope legs end at the slope bottom (z = 0.2).
    for p in pt:
        assert abs(p.polyline_m[0][2] - 0.2) < 1e-9
        assert abs(p.polyline_m[-1][2] - 0.2) < 1e-9


def test_slope_contour_bars_count_positions_cover() -> None:
    """Contour bars on the sloped face of an X mesh: X-running chords on
    the y=min/y=max faces. Rows start one cover above the slope bottom and
    step up-slope at the mesh spacing while staying one cover below the top
    face, so the slope grid reaches the edge with cover. Row z = thickness -
    s*delta_t, perpendicular cover == mesh cover, and each bar is the plain
    chord across the slope face (no corner legs)."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
                cover_bottom_m=0.05, cover_top_m=0.025, slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                layer_side="top")
    contours = _slope_contour_bars(slab, mesh, 0)
    run_m, delta_t = 0.6, 0.30
    face_len = math.hypot(run_m, delta_t)
    spacing = 0.150
    cover_h = 0.025 * face_len / delta_t  # perpendicular cover -> horizontal
    # Rows fill the cover band (bottom cover .. top-face cover), anchored at
    # its bottom and stepping up-slope at the mesh spacing.
    rise = spacing * delta_t / face_len
    row_z = [0.025 + k * rise for k in range(20)]
    row_z = [z for z in row_z if z <= 0.30 - 0.025 + 1e-9]
    assert len(contours) == 2 * len(row_z)
    for z in row_z:
        s = (0.30 - z) / delta_t
        inset = run_m * (1.0 - s) + cover_h
        row_bars = [c for c in contours if abs(c.z_m - z) < 1e-9]
        assert len(row_bars) == 2
        ys = sorted(c.centreline_m[0][1] for c in row_bars)
        assert abs(ys[0] - inset) < 1e-6
        assert abs(ys[1] - (4.0 - inset)) < 1e-6
        for c in row_bars:
            # Bars run in X, parallel to the base edge of the y face.
            (x0, y0), (x1, y1) = c.centreline_m
            assert c.direction == "X" and abs(y0 - y1) < 1e-9
            assert abs(x1 - x0) > 0.0
            # Perpendicular cover to the inclined face == mesh cover.
            d_min = abs(delta_t * y0 - run_m * z) / face_len
            d_max = abs(delta_t * (y0 - 4.0) + run_m * z) / face_len
            assert abs(min(d_min, d_max) - 0.025) < 1e-6
            # The toe row keeps the cover clearance to the base edge too.
            assert min(d_min, d_max) <= 0.025 + 1e-6
            assert abs(min(d_min, d_max) - 0.025) < 1e-6
            # Cutting length = the chord itself, one cover in from the
            # adjacent faces; a plain bar, no legs.
            assert abs(c.cutting_length_m - (6.0 - 2.0 * inset)) < 1e-3
            assert c.plan_length_m == pytest.approx(c.cutting_length_m)
            assert len(c.polyline_m) == 2
            for got, want in zip(c.polyline_m[0], (x0, y0, z), strict=True):
                assert got == pytest.approx(want)


def test_slope_contour_partial_slope_shortens_face() -> None:
    """slope_start_m: the sloped face runs only from the top face down to
    slope_start_m, so every contour row sits between slope_start_m and the
    top face."""
    d10 = BarType(name="D10", diameter_mm=10.0)
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top")
    fc = _slope_contour_bars(
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
             cover_bottom_m=0.05, cover_top_m=0.025, slope_run_m=0.6), mesh, 0)
    pc = _slope_contour_bars(
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
             cover_bottom_m=0.05, cover_top_m=0.025,
             slope_run_m=0.6, slope_start_m=0.2), mesh, 0)
    assert len(fc) > 0 and 0 < len(pc) <= len(fc)
    for c in pc:
        assert 0.2 - 1e-9 <= c.z_m <= 0.30 + 1e-9
        assert {round(p[2], 9) for p in c.polyline_m} == {round(c.z_m, 9)}
    # Full-slope rows reach down to the slab bottom.
    assert min(i.z_m for i in fc) < 0.06
    # Both sets anchor at the toe: the row nearest the base edge exists in
    # each, and the partial slope's rows sit higher (shorter face).
    assert min(i.z_m for i in pc) > min(i.z_m for i in fc)


def test_slope_contour_rows_survive_a_thin_band() -> None:
    """slope_start_m close to the thickness leaves a slope band thinner than
    two covers. The rows must not disappear: the band's cover drops to half
    the band, so the slope keeps its rows."""
    d10 = BarType(name="D10", diameter_mm=10.0)
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top")
    for start in (0.20, 0.25, 0.27, 0.29):
        contours = _slope_contour_bars(
            Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
                 cover_bottom_m=0.05, cover_top_m=0.025,
                 slope_run_m=0.6, slope_start_m=start), mesh, 0)
        assert len(contours) >= 2, f"no slope bars at slope_start {start}"
        zs = sorted({round(c.z_m, 9) for c in contours})
        # Inside the band [slope_start, thickness - cover]: the rows start at
        # the slope bottom and its cover shrinks to half the band.
        assert zs[0] >= start - 1e-9
        assert zs[-1] <= 0.30 - min(0.025, (0.30 - start) / 2.0) + 1e-9
        for c in contours:  # plain chord on the slope face
            assert {round(p[2], 9) for p in c.polyline_m} == {round(c.z_m, 9)}


def test_slope_contour_rows_land_on_a_short_steep_band() -> None:
    """t=600, run=500, slope_start=500 (a 100 mm chamfer): the rows must sit on
    the sloped band, clear of both the base edge and the top-face edge — not
    collapsed onto the top-face outline, which reads as 'no slope bars'."""
    d13 = BarType(name="D13", diameter_mm=13.0)
    mesh = Mesh(direction="X", bar_type=d13, spacing_m=0.150, layer_side="top")
    contours = _slope_contour_bars(
        Slab(points_m=list(RECTANGLE_M), thickness_m=0.60,
             cover_bottom_m=0.05, cover_top_m=0.05,
             slope_run_m=0.5, slope_start_m=0.5), mesh, 0)
    assert len(contours) >= 4  # at least two rows on each flanking face
    insets = {round(min(c.centreline_m[0][1], 4.0 - c.centreline_m[0][1]), 9)
              for c in contours}  # mirror the two flanking faces onto one
    for inset in insets:
        assert 0.05 < inset < 0.45, f"row stranded off the slope band: {inset}"
    for c in contours:
        assert 0.5 - 1e-9 <= c.z_m <= 0.55 + 1e-9


def test_slope_contour_bars_take_hooks() -> None:
    """The slope bars of a hooked mesh are bent like the flat ones: each
    contour bar grows a hook leg at both ends and the cutting length gains
    2*(leg - bend deduction)."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
                cover_bottom_m=0.05, cover_top_m=0.025, slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    plain = _slope_contour_bars(
        slab, Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                   layer_side="top"), 0)
    hooked = _slope_contour_bars(
        slab, Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                   layer_side="top", hook_angle_deg=90), 0)
    assert len(plain) == len(hooked) > 0
    db_m, leg_m = 0.010, 12.0 * 0.010
    per_end = leg_m - 2.0 * db_m
    for p, h in zip(plain, hooked, strict=True):
        assert p.centreline_m == h.centreline_m
        assert len(p.polyline_m) == 2 and len(h.polyline_m) == 4
        assert h.cutting_length_m == pytest.approx(
            p.cutting_length_m + 2.0 * per_end)
        # Hook legs attach at the slope-bottom ends and bend DOWN like any
        # other top bar (never upward).
        for hook, leg in ((h.polyline_m[0], h.polyline_m[1]),
                          (h.polyline_m[-1], h.polyline_m[-2])):
            assert hook[0] == pytest.approx(leg[0], abs=1e-9)
            assert hook[1] == pytest.approx(leg[1], abs=1e-9)
            assert hook[2] < leg[2] - 1e-3


def test_slope_contour_only_on_termination_faces() -> None:
    """A single X top mesh gets X-running contour bars on exactly its two
    flanking faces (y=min/y=max), mirror-symmetric about y = 2; a bottom
    mesh gets none."""
    slab = Slab(points_m=list(RECTANGLE_M), thickness_m=0.30,
                cover_bottom_m=0.05, cover_top_m=0.025, slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top")
    contours = _slope_contour_bars(slab, mesh, 0)
    assert len(contours) > 0
    for c in contours:
        assert c.direction == "X"
        (x0, y0), (x1, y1) = c.centreline_m
        assert abs(y0 - y1) < 1e-9 and abs(x1 - x0) > 0.0
    # The two flanking faces: every bar's y mirrors to another bar about y = 2.
    ys = [c.centreline_m[0][1] for c in contours]
    assert len(ys) % 2 == 0
    for y in ys:
        assert any(abs((4.0 - y) - other) < 1e-6 for other in ys)
    # Bottom mesh: plain full-outline bars, no contour bars.
    bottom = calculate_bars(
        slab, [Mesh(direction="X", bar_type=d10, spacing_m=0.150,
                    layer_side="bottom")])
    assert all(abs((i.centreline_m[1][0] - i.centreline_m[0][0]) - 5.9) < 1e-9
               for i in bottom.instances)


def test_slope_wrap_legs_land_on_base_outline() -> None:
    """Slope wrap on an L-shaped outline: every leg end of every top bar lands
    on the base-outline boundary, at the bottom of the slope."""
    points = [(0.0, 0.0), (6.0, 0.0), (6.0, 2.0), (4.0, 2.0), (4.0, 4.0), (0.0, 4.0)]
    slab = Slab(points_m=points, thickness_m=0.30, cover_bottom_m=0.05,
                cover_top_m=0.025, slope_run_m=0.4)
    d10 = BarType(name="D10", diameter_mm=10.0)
    result = calculate_bars(
        slab, [Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top"),
               Mesh(direction="Y", bar_type=d10, spacing_m=0.150, layer_side="top")])
    footprint = Polygon(points)
    assert len(result.instances) > 0
    # Contour bars (plain 2-point chords) are excluded; the wrapped top bars
    # are the 4-point ones.
    wrapped = [i for i in result.instances if len(i.polyline_m) == 4]
    assert len(wrapped) > 0
    for inst in wrapped:
        poly = inst.polyline_m
        assert len(poly) == 4  # plain wrap: [a, seg_start, seg_end, b]
        for x, y, z in (poly[0], poly[-1]):
            # Legs follow the sloped face down to the slope bottom and stay
            # inside the footprint (never dragged out to the corner).
            assert footprint.contains(Point(x, y))
            assert abs(z) < 1e-9  # slope bottom (no slope_start_m)
