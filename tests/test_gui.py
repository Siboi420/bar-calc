"""GUI tests for geometry editing (undo / ortho / zoom) and mesh dropdowns.

Runs offscreen (no display needed). Synthetic mouse events are issued at a
20 px/m scale so pixel rounding (<= ~0.035 m) stays well inside the 0.08 m
hit radius and half a grid cell.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox

from calc import calculate_bars
from cli import case1_inputs
from geometry_view import (
    ZOOM_MAX,
    ZOOM_MIN,
    ZOOM_STEP,
    GeometryCanvas,
    GeometryPanel,
    snap,
)
from reinf_view import ReinforcementPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _click_event(view_pos: QPointF, event_type: QEvent.Type,
                 button: Qt.MouseButton) -> QMouseEvent:
    return QMouseEvent(event_type, view_pos, view_pos, button, button,
                       Qt.KeyboardModifier.NoModifier)


def _canvas_with_points(points: list[tuple[float, float]]) -> GeometryCanvas:
    """Canvas at 20 px/m so synthetic clicks land within ~0.035 m of target."""
    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    canvas.set_points(points)
    canvas.scale(20.0, 20.0)
    return canvas


def _view_point(canvas: GeometryCanvas, scene_x: float, scene_y: float) -> QPointF:
    return QPointF(canvas.mapFromScene(QPointF(scene_x, scene_y)))


# ------------------------------------------------------------------- undo

def test_undo_walks_back_through_appends(qapp) -> None:
    canvas = GeometryCanvas()
    canvas.append_vertex((0.0, 0.0))
    canvas.append_vertex((1.0, 0.0))
    canvas.append_vertex((1.0, 1.0))
    assert canvas.points_m == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
    assert canvas.undo() and len(canvas.points_m) == 2
    assert canvas.undo() and len(canvas.points_m) == 1
    assert canvas.undo() and len(canvas.points_m) == 0
    assert not canvas.undo()          # history empty


def test_set_points_clears_history(qapp) -> None:
    canvas = GeometryCanvas()
    canvas.append_vertex((0.0, 0.0))
    canvas.set_points([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
    assert not canvas.undo()          # imports/loads are not undoable


def test_undo_after_right_click_delete(qapp) -> None:
    pts = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    canvas = _canvas_with_points(pts)
    vp = _view_point(canvas, 1.0, 0.0)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.RightButton))
    assert len(canvas.points_m) == 3
    assert canvas.undo()
    assert canvas.points_m == pts


def test_undo_after_drag(qapp) -> None:
    pts = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0)]
    canvas = _canvas_with_points(pts)
    grab = _view_point(canvas, 2.0, 0.0)
    canvas.mousePressEvent(_click_event(grab, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    move_to = _view_point(canvas, 2.5, 0.5)
    canvas.mouseMoveEvent(_click_event(move_to, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    assert canvas.points_m[1] == (2.5, 0.5)   # grid-snapped drag target
    canvas.mouseReleaseEvent(_click_event(move_to, QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.LeftButton))
    assert canvas.undo()
    assert canvas.points_m == pts


# ------------------------------------------------------------------ zoom

def _eff_scale(canvas: GeometryCanvas) -> float:
    """Scene units per pixel — the view's true zoom, anchor-independent."""
    a = canvas.mapToScene(QPoint(100, 100))
    b = canvas.mapToScene(QPoint(200, 100))
    return (b.x() - a.x()) / 100.0


def _wheel_event(angle_y: int) -> QWheelEvent:
    pos = QPointF(300.0, 200.0)
    return QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, angle_y),
                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                       Qt.ScrollPhase.NoScrollPhase, False)


def test_wheel_zoom_direction(qapp) -> None:
    # Offscreen the scrollbars stay inert at these scales and Qt's cursor
    # pinning is scrollbar-based, so only the scale change is verifiable;
    # AnchorUnderMouse pins the cursor whenever scrolling is active.
    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    before = _eff_scale(canvas)
    canvas.wheelEvent(_wheel_event(120))     # scroll up → zoom in
    assert abs(_eff_scale(canvas) - before / ZOOM_STEP) < 1e-9
    canvas.wheelEvent(_wheel_event(-120))    # scroll down → zoom out
    assert abs(_eff_scale(canvas) - before) < 1e-9


def test_wheel_zoom_clamps(qapp) -> None:
    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    for _ in range(40):
        canvas.wheelEvent(_wheel_event(120))
    assert abs(_eff_scale(canvas) - 1.0 / ZOOM_MAX) < 1e-9   # scene/px ceiling
    frozen = _eff_scale(canvas)
    canvas.wheelEvent(_wheel_event(120))     # already at the ceiling
    assert _eff_scale(canvas) == frozen

    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    for _ in range(40):
        canvas.wheelEvent(_wheel_event(-120))
    assert abs(_eff_scale(canvas) - 1.0 / ZOOM_MIN) < 1e-9


# ------------------------------------------------------------------ ortho

def test_ortho_add_lands_on_45_family(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0)])
    canvas.ortho_mode = True
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert len(canvas.points_m) == 2
    x, y = canvas.points_m[1]
    # grid-snapped …
    assert abs(x * 10 - round(x * 10)) < 1e-6
    assert abs(y * 10 - round(y * 10)) < 1e-6
    # … on a 45° family line from the predecessor at (0, 0):
    # dy/dx is 0, +/-1 or infinite
    assert min(abs(x), abs(y)) < 1e-9 or abs(abs(x) - abs(y)) < 1e-9


def test_ortho_off_keeps_raw_snapped_click(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0)])
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    cursor = canvas.mapToScene(vp.toPoint())
    assert canvas.points_m[1] == snap((cursor.x(), cursor.y()))
    assert canvas.points_m[1][1] != 0.0   # not projected onto an axis


# ------------------------------------------------------- mesh dropdowns

def test_mesh_direction_side_are_dropdowns(qapp) -> None:
    panel = ReinforcementPanel()
    _slab, meshes = case1_inputs()
    panel.set_meshes(meshes)
    table = panel._mesh_table
    dir0 = table.cellWidget(0, 0)
    side0 = table.cellWidget(0, 4)
    assert isinstance(dir0, QComboBox) and dir0.currentText() == "X"
    assert isinstance(side0, QComboBox) and side0.currentText() == "bottom"
    dir1 = table.cellWidget(1, 0)
    assert isinstance(dir1, QComboBox) and dir1.currentText() == "Y"
    dir0.setCurrentIndex(dir0.findText("Y"))
    side0.setCurrentIndex(side0.findText("top"))
    parsed = panel.meshes
    assert [m.direction for m in parsed] == ["Y", "Y"]
    assert parsed[0].layer_side == "top"


# ----------------------------------------------------------------- smoke

def test_case1_smoke_through_panels(qapp) -> None:
    """Case-1 acceptance numbers survive the GUI round trip (combo parsing
    included): 318.650 m / 196.46 kg."""
    geo = GeometryPanel()
    reinf = ReinforcementPanel()
    slab, meshes = case1_inputs()
    geo.set_slab(slab)
    reinf.set_meshes(meshes)
    result = calculate_bars(geo.get_slab(), reinf.meshes)
    assert abs(result.grand_total_length_m - 318.650) < 1e-3
    assert abs(result.grand_total_weight_kg - 196.46) < 5e-3
