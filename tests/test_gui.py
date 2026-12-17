"""GUI tests for geometry editing (undo / ortho / zoom) and mesh dropdowns.

Runs offscreen (no display needed). Synthetic mouse events are issued at a
20 px/m scale so pixel rounding (<= ~0.035 m) stays well inside the
pixel-based hit radius (10 px = 0.5 m at this scale) and half a grid cell.
"""
from __future__ import annotations

import math
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QPushButton,
    QSplitter,
    QTabWidget,
)

from calc import calculate_bars
from cli import case1_inputs
from geometry_view import (
    GRID_M,
    ZOOM_MAX,
    ZOOM_MIN,
    ZOOM_STEP,
    GeometryCanvas,
    GeometryPanel,
    circle_points,
    snap,
    template_points,
)
from main_window import MainWindow
from model import Mesh, Slab
from reinf_view import ReinforcementPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _click_event(view_pos: QPointF, event_type: QEvent.Type,
                 button: Qt.MouseButton) -> QMouseEvent:
    return QMouseEvent(event_type, view_pos, view_pos, button, button,
                       Qt.KeyboardModifier.NoModifier)


def _key_event(key: Qt.Key) -> QKeyEvent:
    """Key press dispatched straight to canvas.keyPressEvent (offscreen, no
    focus needed); the canvas reads key codes, not the text."""
    return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, "*")


def _canvas_with_points(points: list[tuple[float, float]],
                        scale: float = 20.0) -> GeometryCanvas:
    """Canvas at ``scale`` px/m so synthetic clicks land within ~0.035 m
    of the target (at the default 20 px/m scale)."""
    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    canvas.set_points(points)
    canvas.scale(scale, scale)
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


def _wheel_event(angle_y: int, pos: QPointF | None = None) -> QWheelEvent:
    if pos is None:
        pos = QPointF(300.0, 200.0)
    return QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, angle_y),
                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                       Qt.ScrollPhase.NoScrollPhase, False)


def test_wheel_zoom_pins_cursor(qapp) -> None:
    """The scene point under the wheel stays fixed through zoom in/out."""
    canvas = GeometryCanvas()
    canvas.resize(640, 480)
    canvas.set_points([(0, 0), (6, 0), (6, 4), (0, 4)])
    canvas.fit_view()
    pos = QPointF(300.0, 200.0)
    before = canvas.mapToScene(pos.toPoint())
    for _ in range(5):
        canvas.wheelEvent(_wheel_event(120, pos))
        after = canvas.mapToScene(pos.toPoint())
        # Sub-pixel drift from integer scrollbar rounding, at most.
        assert abs(after.x() - before.x()) < 0.05
        assert abs(after.y() - before.y()) < 0.05
        before = after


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


# ------------------------------------------------------ middle-button pan

def test_middle_button_pans_view(qapp) -> None:
    """Middle-drag pans like Qt's hand tool: the scene follows the cursor,
    so the scene point under a fixed pixel moves by -drag/scale. The fixed
    oversized sceneRect keeps the scroll range live, so the drag works in
    any direction (no minimum-value constraint)."""
    canvas = _canvas_with_points([(0.0, 0.0), (4.0, 0.0), (4.0, 2.0)],
                                 scale=100.0)
    canvas.show()
    qapp.processEvents()
    before = canvas.mapToScene(QPoint(320, 240))
    canvas.mousePressEvent(_click_event(QPointF(350, 250),
                                        QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.MiddleButton))
    canvas.mouseMoveEvent(_click_event(QPointF(300, 200),
                                       QEvent.Type.MouseMove,
                                       Qt.MouseButton.MiddleButton))
    canvas.mouseReleaseEvent(_click_event(QPointF(300, 200),
                                          QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.MiddleButton))
    after = canvas.mapToScene(QPoint(320, 240))
    # -50 px drag at 100 px/m → content moves 0.5 m; fixed pixel gains +0.5 m
    assert abs(after.x() - before.x() - 0.5) < 1e-6
    assert abs(after.y() - before.y() - 0.5) < 1e-6
    assert canvas._pan_anchor is None
    assert canvas._drag_index is None
    assert len(canvas.points_m) == 3                  # nothing edited


def test_pan_works_when_drawing_fits_viewport(qapp) -> None:
    """Regression for the reported 'pan won't work' bug: the old workspace
    sceneRect (12×10 m) fit the viewport at the default 20 px/m scale, so the
    scrollbar range was 0 and middle-drag pan was a silent no-op. The fixed
    oversized sceneRect keeps the range live at every scale — a small drawing
    that fits the view still pans."""
    canvas = _canvas_with_points([(0.0, 0.0), (4.0, 0.0), (4.0, 2.0)])  # 20 px/m
    canvas.show()
    qapp.processEvents()
    before = canvas.mapToScene(QPoint(320, 240))
    canvas.mousePressEvent(_click_event(QPointF(350, 250),
                                        QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.MiddleButton))
    canvas.mouseMoveEvent(_click_event(QPointF(300, 200),
                                       QEvent.Type.MouseMove,
                                       Qt.MouseButton.MiddleButton))
    canvas.mouseReleaseEvent(_click_event(QPointF(300, 200),
                                          QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.MiddleButton))
    after = canvas.mapToScene(QPoint(320, 240))
    # -50 px drag at 20 px/m → fixed pixel gains +2.5 m
    assert abs(after.x() - before.x() - 2.5) < 1e-6
    assert abs(after.y() - before.y() - 2.5) < 1e-6


def test_fit_view_frames_content_and_pan_still_works(qapp) -> None:
    """Fit zooms to the drawn footprint (+ 2 m margin), not the fixed huge
    sceneRect, and middle-drag pan keeps working afterwards."""
    canvas = _canvas_with_points([(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)])
    canvas.show()
    qapp.processEvents()
    canvas.fit_view()
    qapp.processEvents()
    scale = canvas.transform().m11()
    # Fitting the 10×8 m framed slab zooms in; fitting the huge sceneRect
    # would give ~0.006 px/m, so > 1 proves Fit targets the content.
    assert scale > 1.0
    before = canvas.mapToScene(QPoint(320, 240))
    canvas.mousePressEvent(_click_event(QPointF(350, 250),
                                        QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.MiddleButton))
    canvas.mouseMoveEvent(_click_event(QPointF(300, 200),
                                       QEvent.Type.MouseMove,
                                       Qt.MouseButton.MiddleButton))
    canvas.mouseReleaseEvent(_click_event(QPointF(300, 200),
                                          QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.MiddleButton))
    after = canvas.mapToScene(QPoint(320, 240))
    assert abs(after.x() - before.x() - 50 / scale) < 1e-6
    assert abs(after.y() - before.y() - 50 / scale) < 1e-6


# ------------------------------------------------------- drawing mode / keys

def test_esc_exits_drawing_mode(qapp) -> None:
    """The entering click places a point and starts drawing mode; Esc pauses
    it (points intact); the next click resumes appending."""
    canvas = _canvas_with_points([(0.0, 0.0)])
    assert not canvas._drawing
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._drawing and len(canvas.points_m) == 2
    canvas.keyPressEvent(_key_event(Qt.Key.Key_Escape))
    assert not canvas._drawing
    assert canvas._dist_buf == "" and canvas._landing is None
    assert len(canvas.points_m) == 2               # points untouched
    vp2 = _view_point(canvas, 2.0, 0.6)            # clear of the hit radius
    canvas.mousePressEvent(_click_event(vp2, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._drawing and len(canvas.points_m) == 3


def test_distance_entry_places_exact_point(qapp) -> None:
    """Type 2500 + Enter with the crosshair on +X → vertex at exactly 2.5 m."""
    canvas = _canvas_with_points([(0.0, 0.0)])
    canvas._drawing = True
    vp = _view_point(canvas, 3.0, 0.0)
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    for d in "2500":
        canvas.keyPressEvent(_key_event(Qt.Key(ord(d))))
    assert canvas._dist_buf == "2500"
    canvas.keyPressEvent(_key_event(Qt.Key.Key_Return))
    assert canvas._dist_buf == ""
    assert len(canvas.points_m) == 2
    x, y = canvas.points_m[-1]
    assert abs(x - 2.5) < 1e-9 and abs(y) < 1e-9   # exact — no grid snap


def test_distance_entry_ignored_outside_drawing_mode(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0)])     # _drawing is False
    vp = _view_point(canvas, 3.0, 0.0)
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    for d in "2500":
        canvas.keyPressEvent(_key_event(Qt.Key(ord(d))))
    canvas.keyPressEvent(_key_event(Qt.Key.Key_Return))
    assert canvas.points_m == [(0.0, 0.0)]
    assert canvas._dist_buf == ""


# ------------------------------------------------------ canvas overlays

def test_crosshair_tracks_landing_point(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0)])
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    cursor = canvas.mapToScene(vp.toPoint())
    assert canvas._landing == QPointF(*snap((cursor.x(), cursor.y())))
    canvas.ortho_mode = True
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    # nearest 45° ray from the predecessor (0, 0) is the x-axis here
    assert canvas._landing == QPointF(1.0, 0.0)
    # a drag hides the preview
    grab = _view_point(canvas, 0.0, 0.0)
    canvas.mousePressEvent(_click_event(grab, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    assert canvas._cursor is None and canvas._landing is None


def test_handle_hit_radius_screen_relative(qapp) -> None:
    pts = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0)]
    canvas = _canvas_with_points(pts, scale=20.0)   # tolerance 10 px = 0.5 m
    vp = _view_point(canvas, 0.25, 0.0)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._drag_index == 0                  # 0.25 m < 0.5 m → hit
    canvas.mouseReleaseEvent(_click_event(vp, QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.LeftButton))
    canvas = _canvas_with_points(pts, scale=100.0)  # tolerance 10 px = 0.1 m
    vp = _view_point(canvas, 0.25, 0.0)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._drag_index is None               # 0.25 m > 0.1 m → miss
    assert len(canvas.points_m) == 4                # the miss added a vertex


def _render(canvas: GeometryCanvas) -> QImage:
    canvas.show()
    img = QImage(canvas.viewport().size(), QImage.Format.Format_RGB32)
    img.fill(QColor("#ffffff"))
    painter = QPainter(img)
    canvas.render(painter)
    painter.end()
    return img


def _green_run(img: QImage, x: int) -> int:
    """Longest vertical run of #00ff00-family pixels in column x."""
    best = run = 0
    for y in range(img.height()):
        px = QColor(img.pixel(x, y))
        if px.green() > px.red() + 40 and px.green() > 100:
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def test_render_constant_stroke_width(qapp) -> None:
    """A horizontal edge's stroke is the same pixel width at any zoom."""
    pts = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0)]
    runs = []
    for scale in (20.0, 100.0):
        canvas = _canvas_with_points(pts, scale=scale)
        img = _render(canvas)
        mid = canvas.mapFromScene(QPointF(1.0, 0.0))
        assert 0 < mid.x() < img.width() and 0 < mid.y() < img.height()
        runs.append(_green_run(img, round(mid.x())))
    assert all(r >= 1 for r in runs)
    assert abs(runs[0] - runs[1]) <= 1


def test_black_background_renders(qapp) -> None:
    """The viewport paints pitch black (corner pixel away from the polygon)."""
    canvas = _canvas_with_points([(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)])
    img = _render(canvas)
    corner = QColor(img.pixel(2, 2))
    assert corner.red() < 30 and corner.green() < 30 and corner.blue() < 30


def test_crosshair_pixels_render_at_landing(qapp) -> None:
    """End-to-end: crosshair pixels appear at the landing point's device row
    while drawing (device-coordinate alignment check)."""
    canvas = _canvas_with_points([])   # crosshair shows with zero points too
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    canvas._drawing = True             # crosshair is drawing-mode gated
    img = _render(canvas)
    landing = canvas._landing
    assert landing is not None
    land = canvas.mapFromScene(landing)
    y = round(land.y())

    def orange(x: int, yy: int) -> bool:
        px = QColor(img.pixel(x, yy))
        return px.red() > 200 and px.green() > px.blue() and px.blue() < 100

    rows = range(max(0, y - 1), min(img.height(), y + 2))
    assert any(orange(x, yy) for x in (0, 1, 2) for yy in rows)
    assert any(orange(x, yy)
               for x in (img.width() - 1, img.width() - 2, img.width() - 3)
               for yy in rows)


# ------------------------------------------------------- repaint cost

def test_crosshair_hidden_outside_drawing_mode(qapp) -> None:
    """Landing state still tracks hover (status readout), but no crosshair
    pixels render while drawing mode is off."""
    canvas = _canvas_with_points([(0.0, 0.0)])
    vp = _view_point(canvas, 1.0, 0.3)
    canvas.mouseMoveEvent(_click_event(vp, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    assert not canvas._drawing and canvas._landing is not None
    img = _render(canvas)
    landing = canvas._landing
    land = canvas.mapFromScene(landing)
    y = round(land.y())

    def orange(x: int, yy: int) -> bool:
        px = QColor(img.pixel(x, yy))
        return px.red() > 200 and px.green() > px.blue() and px.blue() < 100

    rows = range(max(0, y - 1), min(img.height(), y + 2))
    assert not any(orange(x, yy) for x in (0, 1, 2) for yy in rows)
    assert not any(orange(x, yy)
                   for x in (img.width() - 1, img.width() - 2, img.width() - 3)
                   for yy in rows)


def test_unzoomed_repaint_is_fast(qapp) -> None:
    """Repaint-cost guard: with the grid gone this covers overlay rendering;
    at the default scale-1.0 view it must stay well under 25 ms."""
    canvas = _canvas_with_points([(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                                 scale=1.0)
    img = QImage(canvas.viewport().size(), QImage.Format.Format_RGB32)
    painter = QPainter(img)
    t0 = time.perf_counter()
    for _ in range(20):
        canvas.render(painter)
    dt = (time.perf_counter() - t0) / 20
    painter.end()
    assert dt < 0.025, f"repaint too slow at default zoom: {dt:.3f} s"


# ------------------------------------------------------- mesh dropdowns

def _mesh_cell_widget(panel: ReinforcementPanel, row: int, col: int):
    """The widget for mesh variable ``col`` — Direction/Bar/Mode/Side are
    combos, Colour is a swatch button, the rest are text edits; all live on
    the collapsed detail child."""
    item = panel._mesh_table.topLevelItem(row)
    assert item is not None
    child = item.child(0)
    assert child is not None
    combos, edits, colour_buttons = child.data(0, Qt.ItemDataRole.UserRole)
    for mapping in (combos, edits, colour_buttons):
        if col in mapping:
            return mapping[col]
    raise KeyError(col)

def test_mesh_direction_side_are_dropdowns(qapp) -> None:
    panel = ReinforcementPanel()
    _slab, meshes = case1_inputs()
    panel.set_meshes(meshes)
    dir0 = _mesh_cell_widget(panel, 0, 0)
    side0 = _mesh_cell_widget(panel, 0, 5)
    assert isinstance(dir0, QComboBox) and dir0.currentText() == "X"
    assert isinstance(side0, QComboBox) and side0.currentText() == "bottom"
    dir1 = _mesh_cell_widget(panel, 1, 0)
    assert isinstance(dir1, QComboBox) and dir1.currentText() == "Y"
    dir0.setCurrentIndex(dir0.findText("Y"))
    side0.setCurrentIndex(side0.findText("top"))
    parsed = panel.meshes
    assert [m.direction for m in parsed] == ["Y", "Y"]
    assert parsed[0].layer_side == "top"


def test_mesh_mode_combo_count_mode(qapp) -> None:
    """The Mode combo drives n_bars parsing; count-mode previews report the
    derived spacing; switching back to Spacing mode drops n_bars."""
    panel = ReinforcementPanel()
    slab, meshes = case1_inputs()
    panel.set_slab(slab)
    count_mesh = Mesh(direction="X", bar_type=meshes[0].bar_type,
                      spacing_m=0.150, n_bars=25)
    panel.set_meshes([count_mesh])
    mode0 = _mesh_cell_widget(panel, 0, 2)
    assert isinstance(mode0, QComboBox) and mode0.currentText() == "No. bars"
    assert panel.meshes[0].n_bars == 25
    # 3.95 m inner extent / 25 rows -> 158 mm derived spacing in the preview.
    assert "derived spacing 158 mm" in panel._preview_label.text()
    mode0.setCurrentIndex(0)
    assert panel.meshes[0].n_bars is None


def test_mesh_custom_hook_length_parses(qapp) -> None:
    """The Hook len (mm) column next to Hook (deg) round-trips into
    Mesh.hook_length_m."""
    panel = ReinforcementPanel()
    slab, meshes = case1_inputs()
    panel.set_slab(slab)
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type, spacing_m=0.150,
                hook_angle_deg=90, hook_length_m=0.050)
    panel.set_meshes([mesh])
    assert _cell(panel._mesh_table, 0, 8) == "50"
    assert panel.meshes[0].hook_length_m == pytest.approx(0.050)


def test_mesh_second_bend_columns_parse(qapp) -> None:
    """The Bend 2 angle/length columns round-trip into Mesh.bend2_*."""
    panel = ReinforcementPanel()
    slab, meshes = case1_inputs()
    panel.set_slab(slab)
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type, spacing_m=0.150,
                hook_angle_deg=90, bend2_angle_deg=90, bend2_length_m=0.030)
    panel.set_meshes([mesh])
    assert _cell(panel._mesh_table, 0, 9) == "90"
    assert _cell(panel._mesh_table, 0, 10) == "30"
    parsed = panel.meshes[0]
    assert parsed.bend2_angle_deg == 90
    assert parsed.bend2_length_m == pytest.approx(0.030)


# ---------------------------------------------------------- points table

def _cell(table, row: int, col: int) -> str:
    """Cell text of a QTableWidget, or of a mesh-tree detail child (the mesh
    variables are text edits listed one per line under the collapsed ID row)."""
    if hasattr(table, "item"):
        item = table.item(row, col)
        assert item is not None
        return item.text()
    item = table.topLevelItem(row)
    assert item is not None
    child = item.child(0)
    assert child is not None
    _combos, edits, _colours = child.data(0, Qt.ItemDataRole.UserRole)
    assert col in edits, f"column {col} is a combo, not a text edit"
    return edits[col].text()


def test_points_table_lists_vertices(qapp) -> None:
    """The bottom-left table mirrors the outline vertices in mm and follows
    every edit (append/undo emit changed)."""
    geo = GeometryPanel()
    geo.canvas.append_vertex((0.0, 0.0))
    geo.canvas.append_vertex((2.5, 1.0))
    table = geo._points_table
    assert table.rowCount() == 2
    assert _cell(table, 0, 0) == "1"
    assert _cell(table, 0, 1) == "0"
    assert _cell(table, 0, 2) == "0"
    assert _cell(table, 1, 1) == "2500"
    assert _cell(table, 1, 2) == "1000"
    geo.canvas.undo()
    assert table.rowCount() == 1        # undo keeps the table in sync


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


# ------------------------------------------------------------- two panels

def test_two_panel_split_layout(qapp) -> None:
    """Central widget is a horizontal splitter: left = Geometry/3D,
    right = Reinforcement/Results, right pane defaults to ~1/4 width."""
    win = MainWindow()
    win.resize(1200, 800)
    win.show()
    qapp.processEvents()

    splitter = win.centralWidget()
    assert isinstance(splitter, QSplitter)
    assert splitter.count() == 2
    left, right = splitter.widget(0), splitter.widget(1)
    assert isinstance(left, QTabWidget) and isinstance(right, QTabWidget)
    assert [left.tabText(i) for i in range(left.count())] == ["Geometry", "3D"]
    assert [right.tabText(i) for i in range(right.count())] == ["Reinforcement", "Results"]

    frac = right.width() / win.width()
    assert 0.20 <= frac <= 0.30, f"right pane is {frac:.2%} of window width"
    win.close()


def test_mesh_rows_collapsible(qapp) -> None:
    """A collapsed mesh row shows only its ID/number; expanding it lists every
    variable one per line (combos + text edits on the detail child),
    collapsed by default."""
    panel = ReinforcementPanel()
    slab, meshes = case1_inputs()
    panel.set_slab(slab)
    panel.set_meshes(meshes)
    table = panel._mesh_table
    assert table.topLevelItemCount() == len(meshes)
    for i in range(table.topLevelItemCount()):
        item = table.topLevelItem(i)
        assert item is not None
        assert item.text(0) == str(i + 1)       # the collapsed row = the mesh ID
        assert not item.isExpanded()            # detail collapsed by default
        assert item.childCount() == 1           # the detail row holds the variables
    # The collapsed detail still parses into the mesh.
    assert panel.meshes[0].layer_side == meshes[0].layer_side
    assert panel.meshes[0].cover_m == meshes[0].cover_m
    assert panel.meshes[0].layer_index == meshes[0].layer_index


# ------------------------------------------------------ footing templates

def test_template_points_shapes() -> None:
    """Template outlines match the reference diagram shapes, centred on the
    origin and CCW."""
    square = template_points("Square", {"b": 2.0})
    assert square == [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]
    circle = template_points("Circle", {"d": 2.0})
    assert len(circle) >= 24
    assert all(abs(math.hypot(x, y) - 1.0) < 1e-9 for x, y in circle)
    triangle = template_points("Triangle", {"b": 2.0, "l": 2.0})
    assert triangle == [(-1.0, -1.0), (1.0, -1.0), (0.0, 1.0)]
    trapezoid = template_points("Trapezoid", {"b": 1.0, "B": 2.0, "l": 2.0})
    assert trapezoid == [(-1.0, -1.0), (1.0, -1.0), (0.5, 1.0), (-0.5, 1.0)]


def test_circle_points_chords_stay_on_grid() -> None:
    pts = circle_points(0.0, 0.0, 1.0)
    assert len(pts) >= 24
    n = len(pts)
    segs = [math.hypot(pts[(i + 1) % n][0] - p[0], pts[(i + 1) % n][1] - p[1])
            for i, p in enumerate(pts)]
    assert max(segs) <= GRID_M + 1e-9


# ------------------------------------------------------------- circle tool

def test_circle_tool_click_places_polygon(qapp) -> None:
    canvas = _canvas_with_points([])
    canvas.circle_mode = True
    centre = _view_point(canvas, 2.0, 2.0)
    canvas.mousePressEvent(_click_event(centre, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._circle_centre is not None
    edge = _view_point(canvas, 3.0, 2.0)          # radius 1.0 m
    canvas.mouseMoveEvent(_click_event(edge, QEvent.Type.MouseMove,
                                       Qt.MouseButton.NoButton))
    canvas.mouseReleaseEvent(_click_event(edge, QEvent.Type.MouseButtonRelease,
                                          Qt.MouseButton.LeftButton))
    pts = canvas.points_m
    assert len(pts) >= 24
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    assert abs((max(xs) + min(xs)) / 2.0 - 2.0) < 0.05
    assert abs((max(ys) + min(ys)) / 2.0 - 2.0) < 0.05
    assert abs(max(xs) - min(xs) - 2.0) < 0.05
    assert canvas.undo() and canvas.points_m == []


def test_circle_tool_typed_radius(qapp) -> None:
    canvas = _canvas_with_points([])
    canvas.circle_mode = True
    centre = _view_point(canvas, 1.0, 1.0)
    canvas.mousePressEvent(_click_event(centre, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    for digit in "150":
        canvas.keyPressEvent(_key_event(Qt.Key(ord(digit))))
    canvas.keyPressEvent(_key_event(Qt.Key.Key_Return))
    pts = canvas.points_m
    assert pts
    radius = max(math.hypot(x - 1.0, y - 1.0) for x, y in pts)
    assert abs(radius - 0.15) < 1e-6


def test_circle_tool_esc_cancels(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
    canvas.circle_mode = True
    vp = _view_point(canvas, 2.0, 2.0)
    canvas.mousePressEvent(_click_event(vp, QEvent.Type.MouseButtonPress,
                                        Qt.MouseButton.LeftButton))
    assert canvas._circle_centre is not None
    canvas.keyPressEvent(_key_event(Qt.Key.Key_Escape))
    assert canvas._circle_centre is None
    assert canvas.points_m == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]


# ---------------------------------------------------------- slope overlay

def _yellow_count(img: QImage) -> int:
    def yellow(c: QColor) -> bool:
        return c.red() > 200 and c.green() > 200 and c.blue() < 100

    return sum(
        1
        for x in range(img.width())
        for y in range(img.height())
        if yellow(QColor(img.pixel(x, y)))
    )


def test_slope_lines_render_yellow(qapp) -> None:
    canvas = _canvas_with_points([(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)])
    canvas.fit_view()
    assert _yellow_count(_render(canvas)) == 0      # flat slab: no slope lines
    canvas.slope_run_m = 0.6
    assert _yellow_count(_render(canvas)) > 0       # sloped: dashed corner lines


# ------------------------------------------------------- panel slope param

def test_panel_slope_run_roundtrip(qapp) -> None:
    panel = GeometryPanel()
    panel.canvas.set_points([(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)])
    panel._slope_run.setValue(400.0)
    slab = panel.get_slab()
    assert slab.slope_run_m == pytest.approx(0.4)
    flat = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.15, cover_bottom_m=0.025, cover_top_m=0.025)
    panel.set_slab(flat)
    assert panel._slope_run.value() == 0.0
    assert panel.canvas.slope_run_m == 0.0


def test_panel_slope_start_roundtrip(qapp) -> None:
    panel = GeometryPanel()
    panel.canvas.set_points([(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)])
    panel._thickness.setValue(800.0)   # slope start must stay below thickness
    panel._slope_run.setValue(400.0)
    panel._slope_start.setValue(200.0)
    slab = panel.get_slab()
    assert slab.slope_run_m == pytest.approx(0.4)
    assert slab.slope_start_m == pytest.approx(0.2)
    flat = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.15, cover_bottom_m=0.025, cover_top_m=0.025)
    panel.set_slab(flat)
    assert panel._slope_start.value() == 0.0


def test_mesh_colour_roundtrip(qapp) -> None:
    """Each mesh row carries its own colour button, independent of the bar
    size; the parsed Mesh keeps the colour."""
    panel = ReinforcementPanel()
    slab, meshes = case1_inputs()
    panel.set_slab(slab)
    mesh = Mesh(direction="X", bar_type=meshes[0].bar_type, spacing_m=0.150,
                colour="#ff0000")
    panel.set_meshes([mesh])
    widget = _mesh_cell_widget(panel, 0, 13)
    assert isinstance(widget, QPushButton)
    assert widget.text() == "#ff0000"
    assert panel.meshes[0].colour == "#ff0000"


def test_add_mesh_row_gets_palette_colour(qapp) -> None:
    """New mesh rows start with a distinct palette colour, not the bar
    library colour."""
    panel = ReinforcementPanel()
    panel._add_mesh_row()
    widget = _mesh_cell_widget(panel, 0, 13)
    assert isinstance(widget, QPushButton)
    from reinf_view import MESH_PALETTE
    assert widget.text() in MESH_PALETTE
    assert panel.meshes[0].colour == widget.text()


def test_wayland_log_rule_suppresses_egl_spam() -> None:
    """The nvidia-open eglSwapBuffers spam is silenced by main_window's
    bare-category logging rule; the "*.area" form does NOT match the bare
    category (the original bug — verified behaviourally below on a fresh
    probe category, since disabled state is sticky across rule changes)."""
    import inspect

    from PySide6.QtCore import QLoggingCategory, QtMsgType

    import main_window

    src = inspect.getsource(main_window)
    assert "QT_LOGGING_RULES" in src
    assert "qt.qpa.wayland=false" in src

    probe = "qt.testrules.probe"
    # The QLoggingCategory stub declares bytes, but the runtime needs str.
    # "*.area" form: does not match the bare category -> stays enabled.
    QLoggingCategory.setFilterRules(probe + ".*=false")
    assert QLoggingCategory(probe).isEnabled(  # type: ignore[arg-type]
        QtMsgType.QtWarningMsg)
    # Bare form: matches -> disabled (this is what main_window installs).
    QLoggingCategory.setFilterRules(probe + "=false")
    assert not QLoggingCategory(probe).isEnabled(  # type: ignore[arg-type]
        QtMsgType.QtWarningMsg)
