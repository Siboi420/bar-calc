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

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shapely.geometry import Polygon

from model import Slab
from units import m_to_mm, mm_to_m

GRID_M = 0.100        # 100 mm snap grid
HANDLE_R_M = 0.030    # visual radius of a vertex handle
HIT_RADIUS_M = 0.080  # click tolerance around a vertex
MIN_VERTICES = 3
ZOOM_STEP = 1.2       # wheel zoom factor per notch
ZOOM_MIN = 0.05       # cumulative-zoom clamp bounds (relative to base/fit view)
ZOOM_MAX = 50.0


def snap(p: tuple[float, float]) -> tuple[float, float]:
    """Snap a point to the 100 mm grid (rounded to 1 nm to kill float dust)."""
    return (
        round(round(p[0] / GRID_M) * GRID_M, 9),
        round(round(p[1] / GRID_M) * GRID_M, 9),
    )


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
        self._handles: list[QGraphicsEllipseItem] = []
        self._edges: list[tuple[QGraphicsLineItem, QGraphicsTextItem]] = []
        self._drag_index: int | None = None
        self._history: list[list[tuple[float, float]]] = []  # pre-edit snapshots
        self._zoom = 1.0          # cumulative wheel-zoom factor vs base transform
        self.ortho_mode = False
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setSceneRect(-2.0, -2.0, 12.0, 10.0)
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
        self.rebuild()
        self.changed.emit()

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
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = 1.0  # restart zoom bookkeeping at the fitted view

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

    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:
        super().drawBackground(painter, rect)
        painter.setPen(QPen(QColor("#e0e0e0")))
        i0 = math.floor(rect.left() / GRID_M)
        i1 = math.ceil(rect.right() / GRID_M)
        for i in range(i0, i1 + 1):
            x = i * GRID_M
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        j0 = math.floor(rect.top() / GRID_M)
        j1 = math.ceil(rect.bottom() / GRID_M)
        for j in range(j0, j1 + 1):
            y = j * GRID_M
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        painter.setPen(QPen(QColor("#9e9e9e"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(0.0, rect.top()), QPointF(0.0, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), 0.0), QPointF(rect.right(), 0.0))

    def rebuild(self) -> None:
        self._scene.clear()
        self._handles.clear()
        self._edges.clear()
        edge_pen = QPen(QColor("#1f77b4"), 2)
        handle_pen = QPen(QColor("#d62728"), 1)
        handle_brush = QColor("#ffffff")
        n = len(self._points)
        for i in range(n):
            a = self._points[i]
            b = self._points[(i + 1) % n]
            line = self._scene.addLine(a[0], a[1], b[0], b[1], edge_pen)
            length_mm = m_to_mm(math.hypot(b[0] - a[0], b[1] - a[1]))
            label = self._scene.addText(f"{length_mm:.0f}")
            label.setDefaultTextColor(QColor("#555555"))
            label.setPos((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0 - 0.14)
            self._edges.append((line, label))
        for i, p in enumerate(self._points):
            handle = self._scene.addEllipse(
                p[0] - HANDLE_R_M, p[1] - HANDLE_R_M, 2 * HANDLE_R_M, 2 * HANDLE_R_M,
                handle_pen, handle_brush,
            )
            handle.setData(0, i)
            self._handles.append(handle)

    # ------------------------------------------------------------- mouse

    def _handle_at(self, scene_pos: QPointF) -> int | None:
        best: int | None = None
        best_dist = HIT_RADIUS_M
        for i, handle in enumerate(self._handles):
            centre = handle.sceneBoundingRect().center()
            dist = math.hypot(centre.x() - scene_pos.x(), centre.y() - scene_pos.y())
            if dist < best_dist:
                best_dist = dist
                best = i
        return best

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
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            index = self._handle_at(scene_pos)
            if index is not None:
                self._history.append(list(self._points))
                self._drag_index = index
                return
            target = scene_pos
            if self.ortho_mode and self._points:
                target = self._snap_ortho(target, len(self._points))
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
        scene_pos = self.mapToScene(event.position().toPoint())
        if self._drag_index is None:
            self.readout.emit(
                f"x = {m_to_mm(scene_pos.x()):.0f} mm, y = {m_to_mm(scene_pos.y()):.0f} mm"
            )
            return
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

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            self._zoom_step(ZOOM_STEP if delta > 0 else 1.0 / ZOOM_STEP)

    def _zoom_step(self, factor: float) -> None:
        """Scale by ``factor``, clamped to [ZOOM_MIN, ZOOM_MAX]. The
        AnchorUnderMouse set in __init__ keeps the scene point under the
        cursor pinned while scrolling."""
        new_zoom = min(ZOOM_MAX, max(ZOOM_MIN, self._zoom * factor))
        if new_zoom == self._zoom:
            return
        ratio = new_zoom / self._zoom
        self.scale(ratio, ratio)
        self._zoom = new_zoom

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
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
        entry_row.addStretch(1)
        self._undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self._undo_shortcut.activated.connect(self.canvas.undo)

        params = QHBoxLayout()
        self._thickness = QDoubleSpinBox()
        self._cover_bottom = QDoubleSpinBox()
        self._cover_top = QDoubleSpinBox()
        for spin in (self._thickness, self._cover_bottom, self._cover_top):
            spin.setRange(10.0, 2000.0)
            spin.setSingleStep(5.0)
            spin.setDecimals(0)
            spin.setSuffix(" mm")
        self._thickness.setValue(150.0)
        self._cover_bottom.setValue(25.0)
        self._cover_top.setValue(25.0)
        params.addWidget(QLabel("Thickness"))
        params.addWidget(self._thickness)
        params.addWidget(QLabel("Cover bottom"))
        params.addWidget(self._cover_bottom)
        params.addWidget(QLabel("Cover top"))
        params.addWidget(self._cover_top)
        params.addStretch(1)

        self._area_label = QLabel("Area: —")
        self._perimeter_label = QLabel("Perimeter: —")
        self._status_label = QLabel("Left-click adds a vertex; drag moves; right-click deletes; "
                                    "double-click edits numerically; Shift = orthogonal; "
                                    "wheel = zoom; Ctrl+Z = undo.")

        layout = QVBoxLayout(self)
        layout.addWidget(self.canvas, stretch=1)
        layout.addLayout(entry_row)
        layout.addLayout(params)
        info_row = QHBoxLayout()
        info_row.addWidget(self._area_label)
        info_row.addWidget(self._perimeter_label)
        info_row.addStretch(1)
        layout.addLayout(info_row)
        layout.addWidget(self._status_label)

        self.canvas.changed.connect(self.refresh)
        self.canvas.readout.connect(self._status_label.setText)
        for spin in (self._thickness, self._cover_bottom, self._cover_top):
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
        )

    def set_slab(self, slab: Slab) -> None:
        self._thickness.blockSignals(True)
        self._cover_bottom.blockSignals(True)
        self._cover_top.blockSignals(True)
        self._thickness.setValue(m_to_mm(slab.thickness_m))
        self._cover_bottom.setValue(m_to_mm(slab.cover_bottom_m))
        self._cover_top.setValue(m_to_mm(slab.cover_top_m))
        self._thickness.blockSignals(False)
        self._cover_bottom.blockSignals(False)
        self._cover_top.blockSignals(False)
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

    # ------------------------------------------------------------ actions

    def _add_vertex_dialog(self) -> None:
        dialog = VertexDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.canvas.append_vertex(dialog.values_m())

    def _on_param_changed(self) -> None:
        self.refresh()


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
