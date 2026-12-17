"""3D tab: pyvista scene embedded in the Qt window.

Slab is drawn as a translucent prism (earcut-triangulated caps + side walls)
with green feature edges; bars are tubes at true diameter coloured per mesh
(Mesh.colour, falling back to the bar type colour). The look matches the 2D
CAD canvas: pitch-black background, one directional "sun" light casting
shadows onto an opaque dark ground plane under the slab (the translucent slab
can neither cast nor receive visible shadows), plus a weak headlight fill.
Controls: per-mesh show/hide checkboxes with legend, X/Y cut plane (verified
clip semantics: pyvista's default invert keeps the side opposite the normal),
slab opacity, a stationary XYZ orientation-axes reference, and a reset-view
button. Geometry builds synchronously with a status label for large scenes
(shortcut: scenes stay under a few thousand bars; upgrade to a QThreadPool
worker if a slab ever needs more).
"""
from __future__ import annotations

from typing import cast

import mapbox_earcut
import numpy as np
import pyvista as pv
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from pyvistaqt import QtInteractor

from calc import inset_polygon
from model import BarInstance, CalculationResult, Mesh, Slab
from units import mm_to_m

# --- Viewport rendering (matches the 2D CAD canvas look) --------------------
BG_COLOR = "#000000"       # pitch-black background
EDGE_COLOR = "#00ff00"     # green feature edges (geometry_view.EDGE_COLOR)
GROUND_COLOR = "#303030"   # opaque ground plane — the shadow receiver
GROUND_Z_M = -0.002        # just below the slab bottom (z = 0): no z-fighting
GROUND_MARGIN_M = 1.0      # the ground extends past the slab footprint
SUN_AZIMUTH_DEG = 45.0     # directional "sun" light (the shadow caster)
SUN_ELEVATION_DEG = 55.0
SUN_INTENSITY = 1.0
FILL_INTENSITY = 0.3       # headlight fill so unlit faces are not pure black


def _feature_edges(poly: pv.PolyData) -> pv.PolyData:
    """Sharp edges of a slab mesh as a line mesh (the green CAD overlay)."""
    return poly.extract_feature_edges(feature_angle=20.0)


def earcut_triangles(points: list[tuple[float, float]]) -> tuple[np.ndarray, np.ndarray]:
    """Triangulate a simple polygon ring. Returns vertices (N,2) and tris (M,3)."""
    verts = np.asarray(points, dtype=np.float64)
    rings = np.array([len(verts)], dtype=np.uint32)
    tris = mapbox_earcut.triangulate_float64(verts, rings)
    return verts, np.asarray(tris, dtype=np.int64).reshape(-1, 3)


def build_slab_mesh(slab: Slab) -> pv.PolyData:
    """Closed prism: bottom + top caps triangulated, side walls as quads.
    On a sloped slab the top cap is the base outline mitre-inset by the
    slope run, so the wall quads become the sloped faces. With
    `slope_start_m` an extra ring at that height keeps the wall vertical
    up to it (vertical band + sloped band)."""
    verts, tris = earcut_triangles(slab.points_m)
    n = len(verts)
    t = slab.thickness_m
    if slab.slope_run_m:
        top_verts, top_tris = earcut_triangles(
            inset_polygon(slab.points_m, slab.slope_run_m))
    else:
        top_verts, top_tris = verts, tris
    rings = [np.column_stack([verts, np.zeros(n)])]
    start_m = slab.slope_start_m or 0.0
    if start_m > 0.0:
        rings.append(np.column_stack([verts, np.full(n, start_m)]))
    rings.append(np.column_stack([top_verts, np.full(n, t)]))
    top_base = (len(rings) - 1) * n
    faces: list[int] = []
    for tri in tris:
        faces += [3, int(tri[0]), int(tri[1]), int(tri[2])]  # bottom cap
    for tri in top_tris:
        faces += [3, top_base + int(tri[2]), top_base + int(tri[1]),
                  top_base + int(tri[0])]  # top cap, reversed
    for band in range(len(rings) - 1):
        lo, hi = band * n, (band + 1) * n
        for i in range(n):
            j = (i + 1) % n
            faces += [4, lo + i, lo + j, hi + j, hi + i]  # wall quad
    return pv.PolyData(np.vstack(rings), faces=np.asarray(faces, dtype=np.int64))


def build_bar_lines(instances: list[BarInstance]) -> pv.PolyData:
    """One polyline-per-bar mesh (lines only; the caller tubes it).

    Each bar's 3D drawing polyline (centreline plus extension and hook legs)
    is emitted as consecutive two-point cells — every cell stays a straight
    two-point segment so cut-plane truncation remains exact. Points are
    duplicated per cell; that keeps truncate_for_cut's pairing invariant.

    shortcut: lap overlaps are not modelled; hooks bend at the bar end.
    """
    pts: list[tuple[float, float, float]] = []
    lines: list[int] = []
    for inst in instances:
        poly = inst.polyline_m
        for i in range(len(poly) - 1):
            base = len(pts)
            pts += [poly[i], poly[i + 1]]
            lines += [2, base, base + 1]
    return pv.PolyData(np.asarray(pts, dtype=np.float64),
                       lines=np.asarray(lines, dtype=np.int64))


def truncate_for_cut(mesh: pv.PolyData, axis: str, position_m: float) -> pv.PolyData:
    """Cut bar lines analytically: keep the part with coordinate <= position.

    Bars are straight two-point segments, so truncation against a half-space is
    exact: drop fully-outside bars, trim straddling ones at the plane.
    """
    points = np.asarray(mesh.points, dtype=np.float64).copy()
    ax = 0 if axis == "X" else 1
    keep: list[tuple[int, int]] = []
    extra: list[np.ndarray] = []
    for i in range(0, len(points), 2):
        p0, p1 = points[i], points[i + 1]
        d0, d1 = p0[ax] - position_m, p1[ax] - position_m
        if d0 <= 0.0 and d1 <= 0.0:
            keep.append((i, i + 1))
        elif d0 * d1 < 0.0:  # straddles the plane: trim at the crossing
            t = d0 / (d0 - d1)
            extra.append(p0 + t * (p1 - p0))
            keep.append((i if d0 <= 0.0 else i + 1, len(points) + len(extra) - 1))
    if extra:
        points = np.vstack([points, *extra])
    used = sorted({v for pair in keep for v in pair})
    remap = {old: new for new, old in enumerate(used)}
    points = points[used]
    connectivity = [v for pair in keep
                    for v in (2, remap[pair[0]], remap[pair[1]])]
    return pv.PolyData(points, lines=np.asarray(connectivity, dtype=np.int64))


class _BarSource:
    """Stored geometry for one mesh so cuts can rebuild without re-running calc."""

    def __init__(self, mesh_index: int, lines: pv.PolyData, radius_m: float,
                 colour: str) -> None:
        self.mesh_index = mesh_index
        self.lines = lines
        self.radius_m = radius_m
        self.colour = colour
        self.actor: pv.Actor | None = None
        self.visible = True


class Scene3D(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slab: Slab | None = None
        self._slab_full: pv.PolyData | None = None
        self._slab_actor: pv.Actor | None = None
        self._ground_actor: pv.Actor | None = None
        self._edge_actor: pv.Actor | None = None
        self._bar_sources: list[_BarSource] = []
        self._mesh_checkboxes: list[QCheckBox] = []

        self._status = QLabel("", self)

        self._mesh_box = QScrollArea(self)
        self._mesh_box.setWidgetResizable(True)
        self._mesh_container = QWidget(self)
        self._mesh_layout = QVBoxLayout(self._mesh_container)
        self._mesh_box.setWidget(self._mesh_container)

        self._cut_axis = QComboBox(self)
        self._cut_axis.addItems(["No cut", "Cut along X", "Cut along Y"])
        self._cut_axis.currentIndexChanged.connect(self._apply_cut)
        self._cut_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._cut_slider.setMinimum(0)
        self._cut_slider.setMaximum(100)
        self._cut_slider.setValue(100)
        self._cut_slider.valueChanged.connect(self._apply_cut)

        self._opacity_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._opacity_slider.setMinimum(0)
        self._opacity_slider.setMaximum(100)
        self._opacity_slider.setValue(50)
        self._opacity_slider.valueChanged.connect(self._apply_opacity)

        reset_button = QPushButton("Reset view", self)
        reset_button.clicked.connect(self._reset_camera)

        self._legend = QListWidget(self)
        self._legend.setMaximumHeight(120)

        controls = QVBoxLayout()
        controls.addWidget(QLabel("Meshes:", self))
        controls.addWidget(self._mesh_box)
        controls.addWidget(QLabel("Cut plane:", self))
        controls.addWidget(self._cut_axis)
        controls.addWidget(self._cut_slider)
        controls.addWidget(QLabel("Slab opacity %:", self))
        controls.addWidget(self._opacity_slider)
        controls.addWidget(reset_button)
        controls.addWidget(QLabel("Legend:", self))
        controls.addWidget(self._legend)
        controls.addWidget(self._status)
        controls.addStretch(1)

        side = QWidget(self)
        side.setLayout(controls)
        side.setMaximumWidth(280)

        self.interactor = QtInteractor(self, lighting="none")
        self._setup_rendering()

        row = QHBoxLayout(self)
        row.addWidget(self.interactor, stretch=1)
        row.addWidget(side)

    # ------------------------------------------------------------- scene

    def set_scene(self, slab: Slab, meshes: list[Mesh], result: CalculationResult) -> None:
        """Rebuild the whole 3D scene from a calculation result."""
        # Keep the user's viewpoint across rebuilds: only the first build
        # frames the scene; later edits restore the camera grabbed here.
        camera = ((tuple(self.interactor.camera.position),
                   tuple(self.interactor.camera.focal_point),
                   tuple(self.interactor.camera.up))
                  if self._slab_full is not None else None)
        self.interactor.clear()
        # Lights are stripped by clear(): reinstall the rendering look.
        self._setup_rendering()
        # Stationary XYZ orientation reference in the viewport corner
        # (getattr indirection as in _reset_camera: untyped C-extension base).
        add_axes = getattr(self.interactor, "add_axes")  # noqa: B009
        add_axes(interactive=False)
        self._bar_sources.clear()
        self._mesh_checkboxes.clear()
        while self._mesh_layout.count():
            item = self._mesh_layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._legend.clear()

        self._slab = slab
        n_bars = len(result.instances)
        self._status.setText(f"Building {n_bars} bars…" if n_bars > 500 else "")

        self._slab_full = build_slab_mesh(slab)
        self._slab_actor = self.interactor.add_mesh(
            self._slab_full, color="lightgray",
            opacity=self._opacity_slider.value() / 100.0,
        )
        # Opaque ground plane (the shadow receiver) + green edge overlay.
        # The edge actor stays opaque at any slab opacity.
        self._ground_actor = self.interactor.add_mesh(
            self._build_ground_mesh(), color=GROUND_COLOR, opacity=1.0)
        self._edge_actor = self.interactor.add_mesh(
            _feature_edges(self._slab_full), color=EDGE_COLOR, line_width=2.0)

        for mesh_index, mesh in enumerate(meshes):
            instances = [i for i in result.instances if i.mesh_index == mesh_index]
            if not instances:
                continue
            db_m = mm_to_m(mesh.bar_type.diameter_mm)
            source = _BarSource(mesh_index, build_bar_lines(instances),
                                db_m / 2.0, mesh.colour or mesh.bar_type.colour)
            tubed = cast(pv.PolyData, source.lines.tube(radius=source.radius_m, n_sides=8))
            source.actor = self.interactor.add_mesh(tubed, color=source.colour)
            self._bar_sources.append(source)

            check = QCheckBox(f"Mesh {mesh_index + 1}: {mesh.direction} · "
                              f"{mesh.bar_type.name} · {mesh.layer_side}", self)
            check.setChecked(True)
            check.stateChanged.connect(self._on_mesh_toggled)
            self._mesh_layout.addWidget(check)
            self._mesh_checkboxes.append(check)

            item = QListWidgetItem(
                f"Mesh {mesh_index + 1} — {mesh.direction}, {mesh.bar_type.name}, "
                f"{len(instances)} bars")
            item.setBackground(QColor(mesh.colour or mesh.bar_type.colour))
            self._legend.addItem(item)

        self._apply_cut()
        self._status.clear()
        if camera is None:
            self._reset_camera()
        else:
            self.interactor.camera_position = camera

    def clear_scene(self) -> None:
        self.interactor.clear()
        self._setup_rendering()
        self._bar_sources.clear()
        self._mesh_checkboxes.clear()
        self._slab_full = None
        self._slab_actor = None
        self._ground_actor = None
        self._edge_actor = None
        self._status.clear()

    # ------------------------------------------------------------- rendering

    def _setup_rendering(self) -> None:
        """(Re-)install the viewport look: black background, sun + fill lights,
        shadow pass. Renderer.clear() strips lights, so this runs after every
        clear() (enable_shadows is idempotent)."""
        # getattr indirection + noqa: the checker cannot bind BasePlotter
        # methods through QtInteractor's untyped C-extension base class.
        set_background = getattr(self.interactor, "set_background")  # noqa: B009
        set_background(BG_COLOR)
        sun = pv.Light(light_type="scene light", intensity=SUN_INTENSITY)
        sun.set_direction_angle(SUN_AZIMUTH_DEG, SUN_ELEVATION_DEG)
        self.interactor.add_light(sun)
        # Camera-axis fill so faces turned away from the sun are not black.
        self.interactor.add_light(
            pv.Light(light_type="headlight", intensity=FILL_INTENSITY))
        enable_shadows = getattr(self.interactor, "enable_shadows")  # noqa: B009
        enable_shadows()

    def _build_ground_mesh(self) -> pv.PolyData:
        """Opaque ground plane under the slab footprint: the shadow receiver."""
        assert self._slab is not None
        xs = [p[0] for p in self._slab.points_m]
        ys = [p[1] for p in self._slab.points_m]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) + 2.0 * GROUND_MARGIN_M
        return pv.Plane(center=((min(xs) + max(xs)) / 2.0,
                                (min(ys) + max(ys)) / 2.0, GROUND_Z_M),
                        direction=(0.0, 0.0, 1.0), i_size=size, j_size=size)

    # ------------------------------------------------------------- controls

    def _on_mesh_toggled(self) -> None:
        for index, check in enumerate(self._mesh_checkboxes):
            source = self._bar_sources[index] if index < len(self._bar_sources) else None
            if source is not None and source.actor is not None:
                source.actor.SetVisibility(check.isChecked())

    def _cut_position_m(self, axis: str) -> float:
        assert self._slab is not None
        coords = [p[0] for p in self._slab.points_m] if axis == "X" \
            else [p[1] for p in self._slab.points_m]
        fraction = self._cut_slider.value() / 100.0
        return min(coords) + fraction * (max(coords) - min(coords))

    def _apply_cut(self) -> None:
        """Rebuild bar/slab geometry at the current cut position."""
        mode = self._cut_axis.currentIndex()
        if mode == 0 or self._slab_full is None:
            if self._slab_full is not None:
                if self._slab_actor is not None:
                    self._slab_actor.mapper.SetInputData(self._slab_full)
                if self._edge_actor is not None:
                    self._edge_actor.mapper.SetInputData(_feature_edges(self._slab_full))
            for source in self._bar_sources:
                self._set_source_mesh(source, source.lines)
            return
        axis = "X" if mode == 1 else "Y"
        position_m = self._cut_position_m(axis)
        normal = (1.0, 0.0, 0.0) if axis == "X" else (0.0, 1.0, 0.0)
        origin = np.array([position_m if axis == "X" else 0.0,
                           position_m if axis == "Y" else 0.0, 0.0])
        clipped_slab = self._slab_full.clip(normal=normal, origin=origin)
        if self._slab_actor is not None:
            self._slab_actor.mapper.SetInputData(clipped_slab)
        if self._edge_actor is not None:
            self._edge_actor.mapper.SetInputData(_feature_edges(clipped_slab))
        for source in self._bar_sources:
            truncated = truncate_for_cut(source.lines, axis, position_m)
            self._set_source_mesh(source, truncated)

    def _set_source_mesh(self, source: _BarSource, lines: pv.PolyData) -> None:
        if source.actor is None:
            return
        mesh = cast(pv.PolyData, lines.tube(radius=source.radius_m, n_sides=8)) if lines.n_cells \
            else pv.PolyData()
        source.actor.mapper.SetInputData(mesh)

    def _apply_opacity(self, value: int) -> None:
        if self._slab_actor is not None:
            self._slab_actor.prop.opacity = value / 100.0

    def _reset_camera(self) -> None:
        """Restore the default isometric view, refitted to the scene."""
        # getattr indirection + noqa: the checker cannot bind BasePlotter
        # methods through QtInteractor's untyped C-extension base class.
        self.interactor.camera_position = "iso"
        reset = getattr(self.interactor, "reset_camera")  # noqa: B009
        reset()
