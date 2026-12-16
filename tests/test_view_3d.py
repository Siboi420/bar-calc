"""Pure-geometry tests for the 3D builders (no render window needed)."""
import numpy as np

from calc import calculate_bars
from cli import case1_inputs
from model import Mesh
from view_3d import build_bar_lines, build_slab_mesh, earcut_triangles, truncate_for_cut


def test_earcut_l_shape_area():
    points = [(0.0, 0.0), (6.0, 0.0), (6.0, 2.0), (2.0, 2.0), (2.0, 4.0), (0.0, 4.0)]
    verts, tris = earcut_triangles(points)
    a, b, c = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    cross_z = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) \
        - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    area = abs(cross_z).sum() / 2.0
    assert abs(area - 16.0) < 1e-9


def test_slab_prism_case1():
    slab, _meshes = case1_inputs()
    _, tris = earcut_triangles(slab.points_m)
    prism = build_slab_mesh(slab)
    # two triangulated caps + one wall quad per polygon vertex
    assert prism.n_cells == 2 * len(tris) + len(slab.points_m)
    zmin, zmax = prism.bounds[4], prism.bounds[5]
    assert abs(zmin) < 1e-9 and abs(zmax - slab.thickness_m) < 1e-9


def test_truncate_cut_keeps_half():
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    x_bars = [i for i in result.instances if i.direction == "X"]
    lines = build_bar_lines(x_bars)
    # X bars are rows spread across Y: a Y-cut at the mid-span removes whole rows
    half = truncate_for_cut(lines, "Y", 2.0)
    ys = half.points[:, 1]
    assert ys.max() <= 2.0 + 1e-9
    assert 0 < half.n_cells < lines.n_cells


def test_bar_lines_extended_endpoints():
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    inst = next(i for i in result.instances if i.mesh_index == 0)
    lines = build_bar_lines([inst])
    length_m = float(np.linalg.norm(lines.points[1] - lines.points[0]))
    # plan length is baked into the drawn segment; cut length >= plan length
    assert abs(length_m - inst.plan_length_m) < 1e-6
    assert inst.cutting_length_m >= inst.plan_length_m - 1e-9
    _ = meshes


def test_hooked_bars_render_three_cells():
    """Hooked bars render as 3 two-point cells: hook leg -> A -> B -> hook leg."""
    slab, meshes = case1_inputs()
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type,
                spacing_m=0.150, hook_angle_deg=90)
    result = calculate_bars(slab, [mesh])
    lines = build_bar_lines(result.instances)
    assert lines.n_cells == 3 * len(result.instances)
    for i in range(lines.n_cells):
        assert lines.get_cell(i).n_points == 2


def test_second_bend_bars_render_five_cells():
    """Hook + second bend renders as 5 two-point cells per bar."""
    slab, meshes = case1_inputs()
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type,
                spacing_m=0.150, hook_angle_deg=90, bend2_angle_deg=90)
    result = calculate_bars(slab, [mesh])
    lines = build_bar_lines(result.instances)
    assert lines.n_cells == 5 * len(result.instances)
    for i in range(lines.n_cells):
        assert lines.get_cell(i).n_points == 2


def test_truncate_cut_through_hooked_bars():
    """Cut planes still truncate hooked bars: whole rows leave one side of the
    plane; kept geometry stays at or behind it."""
    slab, meshes = case1_inputs()
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type,
                spacing_m=0.150, hook_angle_deg=90)
    result = calculate_bars(slab, [mesh])
    lines = build_bar_lines(result.instances)
    half = truncate_for_cut(lines, "Y", 2.0)
    assert 0 < half.n_cells < lines.n_cells
    assert half.points[:, 1].max() <= 2.0 + 1e-9
