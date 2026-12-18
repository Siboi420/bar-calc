"""Tests for the 3D tab: pure-geometry builders plus offscreen Scene3D
widget tests (no display needed).
"""
import gc
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from pyvista import _vtk

from calc import calculate_bars
from cli import case1_inputs
from model import BarType, Mesh, Slab
from view_3d import (
    Scene3D,
    _feature_edges,
    build_bar_lines,
    build_slab_mesh,
    earcut_triangles,
    truncate_for_cut,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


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


def test_slab_prism_sloped():
    """Sloped footing: same cell count, but the top cap is the outline inset
    by slope_run_m, so the wall quads become the sloped faces."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.6)
    _, tris = earcut_triangles(slab.points_m)
    prism = build_slab_mesh(slab)
    assert prism.n_cells == 2 * len(tris) + len(slab.points_m)
    zmin, zmax = prism.bounds[4], prism.bounds[5]
    assert abs(zmin) < 1e-9 and abs(zmax - 0.30) < 1e-9
    # Base ring keeps the full 6 x 4 outline; the top ring is inset by 0.6.
    top_pts = prism.points[prism.points[:, 2] > 0.30 - 1e-9]
    assert abs(top_pts[:, 0].max() - top_pts[:, 0].min() - (6.0 - 2 * 0.6)) < 1e-6
    assert abs(top_pts[:, 1].max() - top_pts[:, 1].min() - (4.0 - 2 * 0.6)) < 1e-6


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


def test_scene3d_stationary_axes_reference(qapp):
    """set_scene installs a non-interactive XYZ orientation widget in a corner."""
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    before = {id(o) for o in gc.get_objects()
              if isinstance(o, _vtk.vtkOrientationMarkerWidget)}
    scene = Scene3D()
    scene.set_scene(slab, meshes, result)
    new = [o for o in gc.get_objects()
           if isinstance(o, _vtk.vtkOrientationMarkerWidget) and id(o) not in before]
    assert len(new) == 1
    widget = new[0]
    assert widget.GetEnabled() == 1
    assert widget.GetInteractive() == 0  # stationary: not user-draggable
    x0, y0, x1, y1 = widget.GetViewport()
    assert (x1 - x0) <= 0.25 and (y1 - y0) <= 0.25  # corner widget, not scene geometry


def test_scene3d_reset_view_restores_iso(qapp):
    """Reset view puts the camera back to the default isometric orientation."""
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    scene = Scene3D()
    scene.set_scene(slab, meshes, result)
    interactor = scene.interactor
    interactor.camera_position = "xy"  # simulate a user-rotated view
    scene._reset_camera()
    cam = interactor.camera
    direction = np.array(cam.focal_point) - np.array(cam.position)
    direction = direction / np.linalg.norm(direction)
    assert np.allclose(np.abs(direction), np.full(3, 3.0 ** -0.5), atol=1e-6)
    assert np.allclose(cam.up, (0.0, 0.0, 1.0), atol=1e-6)


def test_scene3d_rebuild_keeps_camera(qapp):
    """An edit-triggered scene rebuild keeps the user's camera view;
    only the first build resets to the default isometric framing."""
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    scene = Scene3D()
    scene.set_scene(slab, meshes, result)
    interactor = scene.interactor
    interactor.camera_position = "xy"  # simulate a user-rotated view
    before = (np.array(interactor.camera.position),
              np.array(interactor.camera.focal_point),
              np.array(interactor.camera.up))
    scene.set_scene(slab, meshes, calculate_bars(slab, meshes))  # edit rebuild
    cam = interactor.camera
    assert np.allclose(np.array(cam.position), before[0], atol=1e-6)
    assert np.allclose(np.array(cam.focal_point), before[1], atol=1e-6)
    assert np.allclose(np.array(cam.up), before[2], atol=1e-6)


def test_slab_prism_sloped_partial():
    """Straight bottom band: an extra ring at slope_start_m keeps the wall
    vertical up to it, then tapers to the inset top cap."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.6, slope_start_m=0.20)
    _, tris = earcut_triangles(slab.points_m)
    n = len(slab.points_m)
    prism = build_slab_mesh(slab)
    # two caps + vertical band + sloped band
    assert prism.n_cells == 2 * len(tris) + 2 * n
    pts = prism.points
    mid = pts[np.isclose(pts[:, 2], 0.20)]
    assert len(mid) == n
    # The band ring keeps the full base outline; the top ring stays inset.
    assert abs(mid[:, 0].max() - mid[:, 0].min() - 6.0) < 1e-6
    assert abs(mid[:, 1].max() - mid[:, 1].min() - 4.0) < 1e-6
    top_pts = pts[np.isclose(pts[:, 2], 0.30)]
    assert abs(top_pts[:, 0].max() - top_pts[:, 0].min() - (6.0 - 2 * 0.6)) < 1e-6


def test_set_scene_uses_mesh_colour(qapp) -> None:
    """Scene3D colours bars per mesh colour, overriding the bar type
    colour."""
    slab, meshes = case1_inputs()
    coloured = Mesh(direction="X", bar_type=meshes[0].bar_type,
                    spacing_m=0.150, colour="#ff0000")
    result = calculate_bars(slab, [coloured])
    scene = Scene3D()
    scene.set_scene(slab, [coloured], result)
    assert scene._bar_sources[0].colour == "#ff0000"
    scene.clear_scene()


def test_feature_edges_extract_slab_edges():
    """The green CAD overlay: sharp edges of the slab prism survive the
    20-degree feature angle (wall-to-cap edges, pure geometry)."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.6)
    edges = _feature_edges(build_slab_mesh(slab))
    assert edges.n_cells > 0


def test_wrapped_bars_render_expected_cells():
    """Slope-wrapped top bars bend the drawing polyline: a plain wrapped bar
    renders as 3 two-point cells, a hooked one as 5. Contour bars (on the
    slope rows, outside the top face) are excluded."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    plain = calculate_bars(slab, [Mesh(direction="X", bar_type=d10,
                                       spacing_m=0.150, layer_side="top")])
    wrapped = [i for i in plain.instances
               if 0.625 <= i.centreline_m[0][1] <= 3.375]
    assert len(wrapped) > 0
    assert build_bar_lines(wrapped).n_cells == 3 * len(wrapped)
    hooked = calculate_bars(slab, [Mesh(direction="X", bar_type=d10,
                                        spacing_m=0.150, layer_side="top",
                                        hook_angle_deg=135)])
    wrapped_h = [i for i in hooked.instances
                 if 0.625 <= i.centreline_m[0][1] <= 3.375]
    assert len(wrapped_h) > 0
    assert build_bar_lines(wrapped_h).n_cells == 5 * len(wrapped_h)


def test_scene3d_rendering_setup(qapp) -> None:
    """Black background, sun + fill lights and the green edge overlay; no
    shadow pass and no ground plane; the lights survive a scene rebuild."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.6)
    d10 = BarType(name="D10", diameter_mm=10.0)
    mesh = Mesh(direction="X", bar_type=d10, spacing_m=0.150, layer_side="top")
    result = calculate_bars(slab, [mesh])
    scene = Scene3D()
    scene.set_scene(slab, [mesh], result)
    renderer = scene.interactor.renderer
    assert renderer.GetBackground() == (0.0, 0.0, 0.0)
    assert len(renderer.lights) == 2  # sun + headlight fill
    assert renderer._render_passes._shadow_map_pass is None
    # No ground plane under the slab.
    assert getattr(scene, "_ground_actor", None) is None
    # Green edge overlay (EDGE_COLOR #00ff00).
    assert scene._edge_actor is not None
    assert np.allclose(scene._edge_actor.prop.color.float_rgb, (0.0, 1.0, 0.0))
    # Lights are stripped by clear(): the rebuild reinstalls them.
    scene.set_scene(slab, [mesh], result)
    assert len(renderer.lights) == 2
    assert renderer._render_passes._shadow_map_pass is None
    scene.clear_scene()
    assert scene._edge_actor is None


def test_scene3d_slab_faces_not_drawn(qapp) -> None:
    """Slab faces are 100% transparent: no slab actor, only edges + bars."""
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)
    scene = Scene3D()
    scene.set_scene(slab, meshes, result)
    assert not hasattr(scene, "_slab_actor")
    assert scene._edge_actor is not None
    assert scene._bar_sources  # bars are drawn
    assert not hasattr(scene, "_opacity_slider")
    scene.clear_scene()
