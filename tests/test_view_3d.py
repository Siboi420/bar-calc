"""Pure-geometry tests for the 3D builders (no render window needed)."""
import numpy as np

from calc import calculate_bars
from cli import case1_inputs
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
