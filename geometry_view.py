"""Geometry tab: interactive plan-view canvas for the slab outline.

Scene units are metres (SI, per the project convention); all user-facing
numbers (grid readout, vertex entry dialog, spin boxes) convert at this
boundary via ``units.py``. The canvas owns nothing global — it holds its own
point list and exposes ``get_slab()`` / ``set_slab()`` so later phases
(Reinforcement, IFC import, project save/load) can feed it without knowing
about Qt.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QResizeEvent,
    QShortcut,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from shapely.geometry import Polygon

from calc import inset_polygon
from model import Slab
from units import m_to_mm, mm_to_m

GRID_M = 0.100        # 100 mm snap grid (invisible logic; the grid is not drawn)
MIN_VERTICES = 3
ZOOM_STEP = 1.2       # wheel zoom factor per notch
ZOOM_MIN = 0.05       # cumulative-zoom clamp bounds (relative to base/fit view)
ZOOM_MAX = 50.0
# Overlays are drawn in device pixels (drawForeground) so stroke widths,
# fonts, handle sizes and click tolerance stay constant on screen at any zoom.
EDGE_PEN_PX = 2       # edge stroke width
LABEL_FONT_PX = 12    # length-label / dimension text size
HANDLE_R_PX = 4       # vertex handle radius
HIT_RADIUS_PX = 10    # click tolerance around a vertex
# Fixed, deliberately huge scene rectangle (x, y, w, h in metres). Keeping it
# far larger than any viewport-at-any-zoom guarantees the scrollbar range is
# never zero, so middle-drag pan works even when the drawing fits the view —
# the old small workspace rect made pan a silent no-op in exactly that state.
SCENE_RECT_M = (-100000.0, -100000.0, 200000.0, 200000.0)
EDGE_COLOR = "#00ff00"    # green polygon on the black viewport
LABEL_COLOR = "#ffffff"
CROSSHAIR_COLOR = "#ff7f0e"
SLOPE_COLOR = "#ffff00"   # dashed base->top-face corner lines (sloped footing)


def snap(p: tuple[float, float]) -> tuple[float, float]:
    """Snap a point to the 100 mm grid (rounded to 1 nm to kill float dust)."""
    return (
        round(round(p[0] / GRID_M) * GRID_M, 9),
        round(round(p[1] / GRID_M) * GRID_M, 9),
    )


def circle_points(cx: float, cy: float, radius_m: float) -> list[tuple[float, float]]:
    """Approximate a circle as a CCW polygon with chords <= GRID_M, so the
    outline stays on the 100 mm snap grid (segment count grows with radius)."""
    n = max(24, math.ceil(2.0 * math.pi * radius_m / GRID_M))
    return [(cx + radius_m * math.cos(2.0 * math.pi * i / n),
             cy + radius_m * math.sin(2.0 * math.pi * i / n)) for i in range(n)]


def template_points(shape: str, dims: dict[str, float]) -> list[tuple[float, float]]:
    """Footing template outlines in metres, centred on the origin, CCW.

    Square/Circle: one width/diameter; Triangle: base b + length l;
    Trapezoid: top b + bottom B + length l (the reference diagram shapes).
    """
    if shape == "Square":
        h = dims["b"] / 2.0
        return [(-h, -h), (h, -h), (h, h), (-h, h)]
    if shape == "Circle":
        return circle_points(0.0, 0.0, dims["d"] / 2.0)
    if shape == "Triangle":
        return [(-dims["b"] / 2.0, -dims["l"] / 2.0),
                (dims["b"] / 2.0, -dims["l"] / 2.0),
                (0.0, dims["l"] / 2.0)]
    if shape == "Trapezoid":
        return [(-dims["B"] / 2.0, -dims["l"] / 2.0),
                (dims["B"] / 2.0, -dims["l"] / 2.0),
                (dims["b"] / 2.0, dims["l"] / 2.0),
                (-dims["b"] / 2.0, dims["l"] / 2.0)]
    raise ValueError(f"Unknown template shape {shape!r}")


class VertexDialog(QDialog):
    """Numeric coordinate entry (mm), returns exact metres — no snapping."""

    def __init__(self, parent: QWidget | None = None, x_mm: float = 0.0, y_mm: float = 0.0) -> None:
        super().__init__(parent)
        self.setWindowTitle("Vertex coordinates")
        form = QVBoxLayout(self)
        inputs = QHBoxLayout()
        self._x = QDoubleSpinBox()
        self._y = QDoubleSpinBox()
        for spin in (self._x, self._y):
            spin.setRange(-50_000.0, 50_000.0)
            spin.setDecimals(1)
            spin.setSuffix(" mm")
            inputs.addWidget(spin)
        self._x.setValue(x_mm)
        self._y.setValue(y_mm)
        form.addLayout(inputs)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addWidget(buttons)

    def values_m(self) -> tuple[float, float]:
        return (mm_to_m(self._x.value()), mm_to_m(self._y.value()))


def _template_spin(value: float) -> QDoubleSpinBox:
    """Dimension spin box for the footing templates (mm)."""
    s = QDoubleSpinBox()
    s.setRange(100.0, 20000.0)
    s.setSingleStep(50.0)
    s.setDecimals(0)
    s.setSuffix(" mm")
    s.setValue(value)
    return s


def _template_page(rows: list[tuple[str, QDoubleSpinBox]]) -> QWidget:
    """One template page: labelled dimension fields in a form layout."""
    w = QWidget()
    form = QFormLayout(w)
    for label, widget in rows:
        form.addRow(label, widget)
    return w


class TemplateDialog(QDialog):
    """Footing shape template: square / circle / triangle / trapezoid with
    the reference diagram's dimensions (mm); returns the outline centred on
    the origin."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Footing template")

        self._shape = QComboBox()
        self._shape.addItems(["Square", "Circle", "Triangle", "Trapezoid"])
        self._square_b = _template_spin(2000.0)
        self._circle_d = _template_spin(2000.0)
        self._tri_b = _template_spin(2000.0)
        self._tri_l = _template_spin(2000.0)
        self._trap_b = _template_spin(1000.0)   # top width b
        self._trap_big_b = _template_spin(2000.0)  # bottom width B
        self._trap_l = _template_spin(2000.0)

        stack = QStackedWidget()
        stack.addWidget(_template_page([("Width B", self._square_b)]))
        stack.addWidget(_template_page([("Diameter D", self._circle_d)]))
        stack.addWidget(_template_page([("Base B", self._tri_b),
                                        ("Length L", self._tri_l)]))
        stack.addWidget(_template_page([("Top b", self._trap_b),
                                        ("Bottom B", self._trap_big_b),
                                        ("Length L", self._trap_l)]))
        self._shape.currentIndexChanged.connect(stack.setCurrentIndex)

        header = QFormLayout()
        header.addRow("Shape", self._shape)
        header.addRow(stack)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(buttons)

    def points_m(self) -> list[tuple[float, float]]:
        shape = self._shape.currentText()
        dims = {
            "Square": {"b": mm_to_m(self._square_b.value())},
            "Circle": {"d": mm_to_m(self._circle_d.value())},
            "Triangle": {"b": mm_to_m(self._tri_b.value()),
                         "l": mm_to_m(self._tri_l.value())},
            "Trapezoid": {"b": mm_to_m(self._trap_b.value()),
                          "B": mm_to_m(self._trap_big_b.value()),
                          "l": mm_to_m(self._trap_l.value())},
        }[shape]
        return template_points(shape, dims)


class GeometryCanvas(QGraphicsView):
    """Plan canvas: left-click adds a vertex, drag moves one, right-click
    deletes, double-click opens numeric entry. Wheel zooms at the cursor.
    With ``ortho_mode`` on, new/dragged vertices snap to the nearest 45° ray
    from their predecessor; otherwise Shift aligns a dragged vertex's x or y
    with its predecessor."""

    changed = Signal()          # polygon data changed
    readout = Signal(str)       # live status-bar text

    def __init__(self, parent: QWidget | None = None) -> None:
        self._scene = QGraphicsScene()
        super().__init__(self._scene)
        self._points: list[tuple[float, float]] = []
        self._cursor: QPointF | None = None      # raw cursor, scene units
        self._landing: QPointF | None = None     # where the next click lands
        self._drag_index: int | None = None
        self._history: list[list[tuple[float, float]]] = []  # pre-edit snapshots
        self._zoom = 1.0          # cumulative wheel-zoom factor vs base transform
        self.ortho_mode = False
        self.circle_mode = False    # circle tool: click centre, then click/type radius
        self._circle_centre: QPointF | None = None
        self._circle_cursor: QPointF | None = None
        self.slope_run_m = 0.0      # > 0: draw dashed base->top-face corner lines
        self._drawing = False     # drawing mode: crosshair / dimension / HUD shown
        self._dist_buf = ""       # typed distance in mm, committed on Enter
        # Middle-drag pan: anchor + scrollbar values at press. Panning moves
        # the scrollbars (Qt's ScrollHandDrag mechanism). The sceneRect is a
        # fixed huge rect (SCENE_RECT_M) so the scroll range is always live.
        # _view_touched: once the user pans/zooms/fits, resize stops re-centring.
        self._pan_anchor: QPointF | None = None
        self._pan_h0 = 0
        self._pan_v0 = 0
        self._view_touched = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setBackgroundBrush(QColor("#000000"))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setSceneRect(*SCENE_RECT_M)
        self.centerOn(0.0, 0.0)
        # wheel-zoom pins the scene point under the cursor
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMinimumSize(640, 480)

    # ---------------------------------------------------------------- model

    @property
    def points_m(self) -> list[tuple[float, float]]:
        return list(self._points)

    def set_points(self, points: list[tuple[float, float]]) -> None:
        """Replace the outline (project open / import / New) — not undoable."""
        self._points = [(float(x), float(y)) for x, y in points]
        self._history.clear()
        self._dist_buf = ""   # typed digits would be stale against a new outline
        self._circle_centre = None
        self._circle_cursor = None
        self.rebuild()
        self.changed.emit()

    def cancel_circle(self) -> None:
        """Drop a pending circle-tool preview (tool toggled off / Esc)."""
        self._circle_centre = None
        self._circle_cursor = None
        self.rebuild()

    def append_vertex(self, p: tuple[float, float]) -> None:
        self._history.append(list(self._points))
        self._points.append((float(p[0]), float(p[1])))
        self.rebuild()
        self.changed.emit()

    def undo(self) -> bool:
        """Restore the points as they were before the last canvas edit.
        Returns False when there is nothing to undo."""
        if not self._history:
            return False
        self._points = self._history.pop()
        self.rebuild()
        self.changed.emit()
        return True

    def fit_view(self) -> None:
        """Zoom so the drawn footprint (+ 2 m margin) fills the viewport.
        The sceneRect is a fixed huge rect, so fitting it is meaningless —
        Fit targets the content; an empty outline re-centres on the origin."""
        if self._points:
            xs = [p[0] for p in self._points]
            ys = [p[1] for p in self._points]
            self.fitInView(
                QRectF(min(xs) - 2.0, min(ys) - 2.0,
                       max(xs) - min(xs) + 4.0, max(ys) - min(ys) + 4.0),
                Qt.AspectRatioMode.KeepAspectRatio,
            )
        else:
            self.centerOn(0.0, 0.0)
        self._zoom = 1.0  # restart zoom bookkeeping at the fitted view
        self._view_touched = True

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._view_touched:
            self._recenter_view()

    def _recenter_view(self) -> None:
        """Keep the content centred until the user moves the view themselves.
        Runs on resize so the initial framing survives the layout resizing the
        canvas after construction (a one-shot centreOn in __init__ goes stale)."""
        if self._points:
            xs = [p[0] for p in self._points]
            ys = [p[1] for p in self._points]
            self.centerOn((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
        else:
            self.centerOn(0.0, 0.0)

    def validate(self) -> tuple[bool, str]:
        """Shapely validity check for the current outline."""
        if len(self._points) < MIN_VERTICES:
            return False, f"Need at least {MIN_VERTICES} vertices."
        polygon = Polygon(self._points)
        if not polygon.is_valid:
            return False, "Self-intersecting or degenerate outline — fix it before calculating."
        if polygon.area <= 0.0:
            return False, "Outline encloses no area."
        return True, ""

    # ------------------------------------------------------------- painting

    def rebuild(self) -> None:
        self.viewport().update()

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:
        """Overlays drawn in device pixels: constant stroke width, font and
        handle size at any zoom. ``t`` maps scene → device; every overlay is
        positioned via ``t.map`` after resetting the painter transform."""
        n = len(self._points)
        if n == 0 and self._landing is None and self._circle_centre is None:
            return
        t = painter.worldTransform()
        painter.save()
        painter.resetTransform()
        if n >= 2:
            pts = [t.map(QPointF(x, y)) for x, y in self._points]
            painter.setPen(QPen(QColor(EDGE_COLOR), EDGE_PEN_PX))
            for i in range(n):
                painter.drawLine(pts[i], pts[(i + 1) % n])
            font = painter.font()
            font.setPixelSize(LABEL_FONT_PX)
            painter.setFont(font)
            painter.setPen(QColor(LABEL_COLOR))
            for i in range(n):
                a, b = self._points[i], self._points[(i + 1) % n]
                length_mm = m_to_mm(math.hypot(b[0] - a[0], b[1] - a[1]))
                mid = t.map(QPointF((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0))
                painter.drawText(
                    QRectF(mid.x() - 500, mid.y() - 14 - LABEL_FONT_PX, 1000, LABEL_FONT_PX),
                    int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
                    f"{length_mm:.0f}",
                )
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QPen(QColor(EDGE_COLOR)))
        for x, y in self._points:
            d = t.map(QPointF(x, y))
            painter.drawEllipse(d, HANDLE_R_PX, HANDLE_R_PX)
        if self.slope_run_m > 0.0 and n >= 3:
            self._draw_slope_lines(painter, t)
        if self._circle_centre is not None:
            self._draw_circle_preview(painter, t)
        if self._drawing and self._landing is not None:
            self._draw_crosshair(painter, t)
            if n >= 1:
                self._draw_dimension(painter, t)
            if self._dist_buf:
                self._draw_distance_hud(painter, t)
        painter.restore()

    def _draw_crosshair(self, painter: QPainter, t: QTransform) -> None:
        """Full-screen crosshair at the tentative landing point."""
        landing = self._landing
        if landing is None:
            return
        d = t.map(landing)
        w = self.viewport().width()
        h = self.viewport().height()
        painter.setPen(QPen(QColor(CROSSHAIR_COLOR), 1))
        painter.drawLine(0, int(d.y()), w - 1, int(d.y()))
        painter.drawLine(int(d.x()), 0, int(d.x()), h - 1)

    def _draw_dimension(self, painter: QPainter, t: QTransform) -> None:
        """Live distance between the last vertex and the tentative point."""
        landing = self._landing
        if landing is None:
            return
        last = t.map(QPointF(*self._points[-1]))
        land = t.map(landing)
        dx, dy = land.x() - last.x(), land.y() - last.y()
        length = math.hypot(dx, dy)
        if length < 1e-6:
            return
        u = QPointF(-dy / length, dx / length)   # perpendicular to the line
        if len(self._points) >= 2:
            cx = sum(p[0] for p in self._points) / len(self._points)
            cy = sum(p[1] for p in self._points) / len(self._points)
            c = t.map(QPointF(cx, cy))
            if u.x() * (c.x() - last.x()) + u.y() * (c.y() - last.y()) > 0:
                u = -u                          # offset away from the centroid
        off = 28.0
        a = QPointF(last.x() + u.x() * off, last.y() + u.y() * off)
        b = QPointF(land.x() + u.x() * off, land.y() + u.y() * off)
        painter.setPen(QPen(QColor(LABEL_COLOR), 1))
        painter.drawLine(a, b)
        for p in (a, b):                        # 8 px perpendicular end ticks
            painter.drawLine(
                QPointF(p.x() - u.x() * 4, p.y() - u.y() * 4),
                QPointF(p.x() + u.x() * 4, p.y() + u.y() * 4),
            )
        font = painter.font()
        font.setPixelSize(LABEL_FONT_PX)
        painter.setFont(font)
        dist_mm = m_to_mm(math.hypot(landing.x() - self._points[-1][0],
                                     landing.y() - self._points[-1][1]))
        mx, my = (a.x() + b.x()) / 2.0, (a.y() + b.y()) / 2.0 - 4
        painter.drawText(
            QRectF(mx - 500, my - LABEL_FONT_PX, 1000, LABEL_FONT_PX),
            int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
            f"{dist_mm:.0f}",
        )

    def _draw_distance_hud(self, painter: QPainter, t: QTransform) -> None:
        """Typed-distance readout beside the landing point (drawing mode only)."""
        landing = self._landing
        if landing is None:
            return
        d = t.map(landing)
        font = painter.font()
        font.setPixelSize(LABEL_FONT_PX)
        painter.setFont(font)
        painter.setPen(QColor(LABEL_COLOR))
        painter.drawText(QPointF(d.x() + 12, d.y() + 16), f"{self._dist_buf} mm")

    def _draw_slope_lines(self, painter: QPainter, t: QTransform) -> None:
        """Dashed base→top-face corner lines of a sloped footing (the sloped
        faces seen in plan), mirroring calc.inset_polygon."""
        try:
            top = inset_polygon(self._points, self.slope_run_m)
        except ValueError:
            return   # run too large for the outline — nothing meaningful to draw
        painter.setPen(QPen(QColor(SLOPE_COLOR), 1, Qt.PenStyle.DashLine))
        for (bx, by), (tx, ty) in zip(self._points, top, strict=True):
            painter.drawLine(t.map(QPointF(bx, by)), t.map(QPointF(tx, ty)))

    def _draw_circle_preview(self, painter: QPainter, t: QTransform) -> None:
        """Crosshair at the pending circle centre + dashed circle at the
        current radius, with the radius in mm."""
        centre = self._circle_centre
        if centre is None:
            return
        d = t.map(centre)
        w = self.viewport().width()
        h = self.viewport().height()
        painter.setPen(QPen(QColor(CROSSHAIR_COLOR), 1))
        painter.drawLine(0, int(d.y()), w - 1, int(d.y()))
        painter.drawLine(int(d.x()), 0, int(d.x()), h - 1)
        cursor = self._circle_cursor
        if cursor is not None:
            c = t.map(cursor)
            radius_px = math.hypot(c.x() - d.x(), c.y() - d.y())
            pen = QPen(QColor(CROSSHAIR_COLOR), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawEllipse(d, radius_px, radius_px)
            font = painter.font()
            font.setPixelSize(LABEL_FONT_PX)
            painter.setFont(font)
            radius_mm = m_to_mm(math.hypot(cursor.x() - centre.x(),
                                           cursor.y() - centre.y()))
            painter.setPen(QColor(LABEL_COLOR))
            painter.drawText(QPointF(c.x() + 12, c.y() + 16),
                             f"R {radius_mm:.0f} mm")

    # ------------------------------------------------------------- mouse

    def _handle_at(self, scene_pos: QPointF) -> int | None:
        best: int | None = None
        best_dist = HIT_RADIUS_PX / self.transform().m11()  # px → scene units
        for i, (x, y) in enumerate(self._points):
            dist = math.hypot(x - scene_pos.x(), y - scene_pos.y())
            if dist < best_dist:
                best_dist = dist
                best = i
        return best

    def _landing_point(self, cursor: QPointF) -> QPointF:
        """Where the next left-click will land: the same ortho + grid snap
        the press handler applies."""
        target = cursor
        if self.ortho_mode and self._points:
            target = self._snap_ortho(target, len(self._points))
        return QPointF(*snap((target.x(), target.y())))

    def _snap_ortho(self, target: QPointF, index: int) -> QPointF:
        """Project the cursor onto the nearest 45° ray from the predecessor."""
        prev = self._points[(index - 1) % len(self._points)]
        dx = target.x() - prev[0]
        dy = target.y() - prev[1]
        if dx == 0.0 and dy == 0.0:
            return QPointF(prev[0], prev[1])
        k = round(math.atan2(dy, dx) / (math.pi / 4))
        ux, uy = math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)
        dist = dx * ux + dy * uy
        return QPointF(prev[0] + dist * ux, prev[1] + dist * uy)

    def _orthogonalise(self, cursor: QPointF, index: int) -> QPointF:
        """Snap the dragged vertex to share x or y with its predecessor."""
        n = len(self._points)
        prev = self._points[(index - 1) % n]
        candidates = [
            QPointF(prev[0], cursor.y()),
            QPointF(cursor.x(), prev[1]),
        ]
        return min(candidates, key=lambda c: (c.x() - cursor.x()) ** 2 + (c.y() - cursor.y()) ** 2)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_anchor = event.position()
            self._pan_h0 = self.horizontalScrollBar().value()
            self._pan_v0 = self.verticalScrollBar().value()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            index = self._handle_at(scene_pos)
            if index is not None:
                self._history.append(list(self._points))
                self._drag_index = index
                return
            if self.circle_mode:
                self._circle_centre = QPointF(*snap((scene_pos.x(), scene_pos.y())))
                self._circle_cursor = scene_pos
                self._dist_buf = ""
                self.readout.emit(
                    "Circle: move to set the radius; click, or type a radius in mm "
                    "+ Enter. Esc cancels.")
                self.viewport().update()
                return
            target = scene_pos
            if self.ortho_mode and self._points:
                target = self._snap_ortho(target, len(self._points))
            self._drawing = True      # the entering click also places the point
            self._dist_buf = ""
            self.append_vertex(snap((target.x(), target.y())))
            return
        if event.button() == Qt.MouseButton.RightButton and self._points:
            scene_pos = self.mapToScene(event.position().toPoint())
            index = self._handle_at(scene_pos)
            if index is None:
                return
            if len(self._points) <= MIN_VERTICES:
                self.readout.emit(f"Cannot delete: minimum {MIN_VERTICES} vertices.")
                return
            self._history.append(list(self._points))
            del self._points[index]
            self.rebuild()
            self.changed.emit()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pan_anchor is not None:
            pos = event.position()
            dx = pos.x() - self._pan_anchor.x()
            dy = pos.y() - self._pan_anchor.y()
            self.horizontalScrollBar().setValue(self._pan_h0 - int(dx))
            self.verticalScrollBar().setValue(self._pan_v0 - int(dy))
            self._view_touched = True
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        if self._drag_index is None and self._circle_centre is not None:
            self._circle_cursor = scene_pos
            radius = math.hypot(scene_pos.x() - self._circle_centre.x(),
                                scene_pos.y() - self._circle_centre.y())
            self.readout.emit(
                f"Circle radius = {m_to_mm(radius):.0f} mm — click to place, "
                "or type a radius + Enter")
            self.viewport().update()
            return
        if self._drag_index is None:
            self._cursor = scene_pos
            self._landing = self._landing_point(scene_pos)
            self.readout.emit(
                f"x = {m_to_mm(scene_pos.x()):.0f} mm, y = {m_to_mm(scene_pos.y()):.0f} mm"
            )
            self.viewport().update()
            return
        self._cursor = None
        self._landing = None
        index = self._drag_index
        target = scene_pos
        if self.ortho_mode:
            target = self._snap_ortho(target, index)
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            target = self._orthogonalise(target, index)
        target = snap((target.x(), target.y()))
        self._points[index] = (float(target[0]), float(target[1]))
        self.rebuild()
        n = len(self._points)
        a = self._points[(index - 1) % n]
        b = self._points[index]
        c = self._points[(index + 1) % n]
        prev_len = m_to_mm(math.hypot(b[0] - a[0], b[1] - a[1]))
        next_len = m_to_mm(math.hypot(c[0] - b[0], c[1] - b[1]))
        self.readout.emit(
            f"Vertex {index + 1}: x = {m_to_mm(b[0]):.0f} mm, y = {m_to_mm(b[1]):.0f} mm | "
            f"edges {prev_len:.0f} / {next_len:.0f} mm"
        )

    def leaveEvent(self, event: QEvent) -> None:
        self._cursor = None
        self._landing = None
        if self._circle_centre is not None:
            self._circle_cursor = None
        self.viewport().update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            self._zoom_step(ZOOM_STEP if delta > 0 else 1.0 / ZOOM_STEP,
                            event.position())

    def _zoom_step(self, factor: float, at: QPointF | None = None) -> None:
        """Scale by ``factor``, clamped to [ZOOM_MIN, ZOOM_MAX]. When ``at``
        (a viewport point) is given, the scene point under it stays pinned.
        Qt's AnchorUnderMouse cannot do this alone: it anchors on
        lastMouseMoveScenePoint, which our mouseMoveEvent override never
        feeds to the base class."""
        new_zoom = min(ZOOM_MAX, max(ZOOM_MIN, self._zoom * factor))
        if new_zoom == self._zoom:
            return
        ratio = new_zoom / self._zoom
        anchor = self.mapToScene(at.toPoint()) if at is not None else None
        self.scale(ratio, ratio)
        self._zoom = new_zoom
        if at is not None and anchor is not None:
            # Scrollbar values are device pixels — the same mechanism the
            # middle-drag pan uses; the oversized sceneRect keeps the
            # scrollbar range live at every zoom.
            mapped = self.mapFromScene(anchor)
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() + int(mapped.x() - at.x()))
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() + int(mapped.y() - at.y()))
        self._view_touched = True

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._pan_anchor is not None:
            self._pan_anchor = None
            return
        if (event.button() == Qt.MouseButton.LeftButton
                and self._drag_index is None and self._circle_centre is not None):
            self._commit_circle()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag_index is not None:
            self._drag_index = None
            self.changed.emit()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            index = self._handle_at(scene_pos)
            if index is not None:
                p = self._points[index]
                dialog = VertexDialog(self, m_to_mm(p[0]), m_to_mm(p[1]))
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    self._history.append(list(self._points))
                    self._points[index] = dialog.values_m()
                    self.rebuild()
                    self.changed.emit()
                return
        super().mouseDoubleClickEvent(event)

    # -------------------------------------------------------------- keys

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Esc exits drawing mode. While drawing, digits and ``.`` build a
        distance buffer (mm) that Enter/Return commits along the crosshair
        direction; Backspace edits the buffer."""
        if event.key() == Qt.Key.Key_Escape:
            self._drawing = False
            self._circle_centre = self._circle_cursor = None
            self._dist_buf = ""
            self._landing = None
            self.viewport().update()
            return
        if (self._drawing or self._circle_centre is not None) and self._drag_index is None:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self._circle_centre is not None:
                    radius = self._typed_value_m()
                    if radius is not None:
                        self._commit_circle(radius)
                else:
                    self._commit_distance()
                self.viewport().update()
                return
            if key == Qt.Key.Key_Backspace:
                self._dist_buf = self._dist_buf[:-1]
                self.viewport().update()
                return
            if len(self._dist_buf) < 8:
                if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
                    self._dist_buf += str(key - Qt.Key.Key_0)
                    self.viewport().update()
                    return
                if key == Qt.Key.Key_Period:
                    self._dist_buf += "."
                    self.viewport().update()
                    return
        super().keyPressEvent(event)

    def _commit_distance(self) -> None:
        """Place a vertex at the typed distance (mm) from the last point,
        along the crosshair direction. Exact — no grid snap, or typed
        distances would be meaningless. Undoable via append_vertex history."""
        step = self._typed_value_m()
        if step is None or not self._points:
            return
        last = self._points[-1]
        dx = dy = 0.0
        if self._landing is not None:      # ortho-aware: _landing already applies it
            dx = self._landing.x() - last[0]
            dy = self._landing.y() - last[1]
        if dx == 0.0 and dy == 0.0:
            # preview missing or coincident: extend the last segment, else +X
            if len(self._points) >= 2:
                dx = last[0] - self._points[-2][0]
                dy = last[1] - self._points[-2][1]
            else:
                dx = 1.0
        length = math.hypot(dx, dy)
        self.append_vertex((last[0] + dx / length * step,
                            last[1] + dy / length * step))

    def _typed_value_m(self) -> float | None:
        """Consume the digit buffer as a positive millimetre value; None if
        empty/invalid/zero (the buffer is cleared either way)."""
        try:
            value = float(self._dist_buf)
        except ValueError:
            value = 0.0
        self._dist_buf = ""
        return mm_to_m(value) if value > 0.0 else None

    def _commit_circle(self, typed_radius_m: float | None = None) -> None:
        """Place the circle-tool outline (click radius or typed radius in m).
        Undoable via the same history as vertex edits."""
        centre = self._circle_centre
        if centre is None:
            return
        cursor = self._circle_cursor
        dx = cursor.x() - centre.x() if cursor is not None else 1.0
        dy = cursor.y() - centre.y() if cursor is not None else 0.0
        self._circle_centre = self._circle_cursor = None
        self._dist_buf = ""
        if typed_radius_m is None:
            radius = math.hypot(dx, dy)
        else:
            radius = typed_radius_m
            length = math.hypot(dx, dy)
            if length > 1e-9:
                dx, dy = dx / length, dy / length
            else:
                dx, dy = 1.0, 0.0   # typed radius with no direction: +X
        if radius < GRID_M / 2.0:
            self.readout.emit("Circle cancelled: radius below the 100 mm snap grid.")
            self.viewport().update()
            return
        self._history.append(list(self._points))
        self._points = circle_points(centre.x(), centre.y(), radius)
        self.rebuild()
        self.changed.emit()
        self.readout.emit(f"Circle placed: Ø {m_to_mm(2.0 * radius):.0f} mm.")


class GeometryPanel(QWidget):
    """The Geometry tab: canvas + numeric entry button + slab parameters +
    area/perimeter/status readouts. Feed it with ``set_slab`` (IFC import,
    project load) and take it back with ``get_slab``."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = GeometryCanvas(self)

        entry_row = QHBoxLayout()
        add_by_coords = QPushButton("Add vertex by coordinates…")
        add_by_coords.clicked.connect(self._add_vertex_dialog)
        entry_row.addWidget(add_by_coords)
        undo_button = QPushButton("Undo")
        undo_button.setToolTip("Ctrl+Z")
        undo_button.clicked.connect(self.canvas.undo)
        entry_row.addWidget(undo_button)
        fit_button = QPushButton("Fit")
        fit_button.clicked.connect(self.canvas.fit_view)
        entry_row.addWidget(fit_button)
        self._ortho_box = QCheckBox("Ortho")
        self._ortho_box.toggled.connect(lambda on: setattr(self.canvas, "ortho_mode", on))
        entry_row.addWidget(self._ortho_box)
        self._circle_box = QPushButton("Circle")
        self._circle_box.setCheckable(True)
        self._circle_box.setToolTip(
            "Circle tool: click the centre, then click (or type a radius in mm + Enter)")
        self._circle_box.toggled.connect(self._on_circle_toggled)
        entry_row.addWidget(self._circle_box)
        template_button = QPushButton("Template…")
        template_button.setToolTip(
            "Insert a square / circle / triangle / trapezoid footing template")
        template_button.clicked.connect(self._insert_template)
        entry_row.addWidget(template_button)
        entry_row.addStretch(1)
        self._undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self._undo_shortcut.activated.connect(self.canvas.undo)

        params = QHBoxLayout()
        self._thickness = QDoubleSpinBox()
        self._cover_bottom = QDoubleSpinBox()
        self._cover_top = QDoubleSpinBox()
        self._slope_run = QDoubleSpinBox()
        self._slope_start = QDoubleSpinBox()
        for spin in (self._thickness, self._cover_bottom, self._cover_top):
            spin.setRange(10.0, 2000.0)
            spin.setSingleStep(5.0)
            spin.setDecimals(0)
            spin.setSuffix(" mm")
        self._slope_run.setRange(0.0, 5000.0)   # 0 = flat slab
        self._slope_run.setSingleStep(50.0)
        self._slope_run.setDecimals(0)
        self._slope_run.setSuffix(" mm")
        self._slope_start.setRange(0.0, 2000.0)  # 0 = slope from the bottom face
        self._slope_start.setSingleStep(50.0)
        self._slope_start.setDecimals(0)
        self._slope_start.setSuffix(" mm")
        self._thickness.setValue(150.0)
        self._cover_bottom.setValue(25.0)
        self._cover_top.setValue(25.0)
        params.addWidget(QLabel("Thickness"))
        params.addWidget(self._thickness)
        params.addWidget(QLabel("Cover bottom"))
        params.addWidget(self._cover_bottom)
        params.addWidget(QLabel("Cover top"))
        params.addWidget(self._cover_top)
        params.addWidget(QLabel("Slope run"))
        params.addWidget(self._slope_run)
        params.addWidget(QLabel("Slope start"))
        params.addWidget(self._slope_start)
        params.addStretch(1)

        self._area_label = QLabel("Area: —")
        self._perimeter_label = QLabel("Perimeter: —")
        self._status_label = QLabel("Click to draw (the first click starts; 100 mm snap, "
                                    "ortho-aware); type a distance in mm + Enter to place "
                                    "the next vertex along the crosshair; Esc exits drawing "
                                    "mode. Template… inserts square/circle/triangle/"
                                    "trapezoid footings; Circle tool: click the centre, "
                                    "then click or type a radius + Enter; Slope run > 0 "
                                    "makes a sloped footing (top face inset, dashed "
                                    "corner lines); Slope start = height of the straight "
                                    "bottom band (needs Slope run). Drag moves; right-click "
                                    "deletes; double-click edits numerically; Shift = "
                                    "orthogonal; middle-drag = pan; wheel = zoom; "
                                    "Ctrl+Z = undo.")
        # Wrap instead of forcing the window wide (its text width was the
        # left pane's minimumSizeHint, breaking the 3:1 splitter default).
        self._status_label.setWordWrap(True)
        self._points_table = QTableWidget(0, 3)
        self._points_table.setHorizontalHeaderLabels(["#", "X (mm)", "Y (mm)"])
        self._points_table.verticalHeader().setVisible(False)
        self._points_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self._points_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._points_table.setMinimumWidth(260)
        self._points_table.setMaximumHeight(200)

        layout = QVBoxLayout(self)
        layout.addWidget(self.canvas, stretch=1)
        layout.addLayout(entry_row)
        layout.addLayout(params)
        bottom = QHBoxLayout()
        bottom.addWidget(self._points_table)   # point table: bottom left
        side = QVBoxLayout()
        info_row = QHBoxLayout()
        info_row.addWidget(self._area_label)
        info_row.addWidget(self._perimeter_label)
        info_row.addStretch(1)
        side.addLayout(info_row)
        side.addWidget(self._status_label)
        bottom.addLayout(side, stretch=1)
        layout.addLayout(bottom)

        self.canvas.changed.connect(self.refresh)
        self.canvas.changed.connect(self._refresh_points_table)
        self.canvas.readout.connect(self._status_label.setText)
        for spin in (self._thickness, self._cover_bottom, self._cover_top,
                     self._slope_run, self._slope_start):
            spin.valueChanged.connect(self._on_param_changed)

    # ------------------------------------------------------------- model

    def get_slab(self) -> Slab:
        ok, reason = self.canvas.validate()
        if not ok:
            raise ValueError(reason)
        return Slab(
            points_m=self.canvas.points_m,
            thickness_m=mm_to_m(self._thickness.value()),
            cover_bottom_m=mm_to_m(self._cover_bottom.value()),
            cover_top_m=mm_to_m(self._cover_top.value()),
            slope_run_m=(mm_to_m(self._slope_run.value())
                         if self._slope_run.value() > 0.0 else None),
            slope_start_m=(mm_to_m(self._slope_start.value())
                           if self._slope_start.value() > 0.0 else None),
        )

    def set_slab(self, slab: Slab) -> None:
        self._thickness.blockSignals(True)
        self._cover_bottom.blockSignals(True)
        self._cover_top.blockSignals(True)
        self._slope_run.blockSignals(True)
        self._slope_start.blockSignals(True)
        self._thickness.setValue(m_to_mm(slab.thickness_m))
        self._cover_bottom.setValue(m_to_mm(slab.cover_bottom_m))
        self._cover_top.setValue(m_to_mm(slab.cover_top_m))
        self._slope_run.setValue(m_to_mm(slab.slope_run_m or 0.0))
        self._slope_start.setValue(m_to_mm(slab.slope_start_m or 0.0))
        self._thickness.blockSignals(False)
        self._cover_bottom.blockSignals(False)
        self._cover_top.blockSignals(False)
        self._slope_run.blockSignals(False)
        self._slope_start.blockSignals(False)
        self.canvas.slope_run_m = m_to_mm(slab.slope_run_m or 0.0)
        self.canvas.set_points(slab.points_m)

    def refresh(self) -> None:
        ok, reason = self.canvas.validate()
        if not ok:
            self._area_label.setText("Area: —")
            self._perimeter_label.setText("Perimeter: —")
            self._status_label.setText(reason)
            return
        polygon = Polygon(self.canvas.points_m)
        self._area_label.setText(f"Area: {polygon.area:.2f} m²")
        self._perimeter_label.setText(f"Perimeter: {polygon.length:.2f} m")

    def _refresh_points_table(self) -> None:
        """Mirror the outline vertices into the bottom-left table (mm)."""
        points = self.canvas.points_m
        self._points_table.setRowCount(len(points))
        for i, (x, y) in enumerate(points):
            self._points_table.setItem(i, 0, QTableWidgetItem(str(i + 1)))
            self._points_table.setItem(i, 1, QTableWidgetItem(f"{m_to_mm(x):.0f}"))
            self._points_table.setItem(i, 2, QTableWidgetItem(f"{m_to_mm(y):.0f}"))

    # ------------------------------------------------------------ actions

    def _add_vertex_dialog(self) -> None:
        dialog = VertexDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.canvas.append_vertex(dialog.values_m())

    def _on_circle_toggled(self, on: bool) -> None:
        self.canvas.circle_mode = on
        if not on:
            self.canvas.cancel_circle()

    def _insert_template(self) -> None:
        dialog = TemplateDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.canvas.set_points(dialog.points_m())
            self.canvas.fit_view()

    def _on_param_changed(self) -> None:
        self.canvas.slope_run_m = mm_to_m(self._slope_run.value())
        self.canvas.viewport().update()
        # changed drives the panel refresh, the vertex table and the main
        # window recalculation — so Results and the 3D viewport stay in sync
        # with every parameter edit (slope run / slope start / covers).
        self.canvas.changed.emit()


if __name__ == "__main__":
    import sys

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    window = QWidget()
    window.setWindowTitle("bar-calc — Geometry (Phase 2)")
    layout = QVBoxLayout(window)
    panel = GeometryPanel(window)
    layout.addWidget(panel)
    window.resize(900, 700)
    window.show()
    sys.exit(app.exec())
