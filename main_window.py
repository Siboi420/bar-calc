"""Main window: Geometry/3D left pane, Reinforcement/Results right pane (splitter)
with a File menu."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# NVIDIA open kernel module + Wayland: Qt's wayland backend intermittently
# fails eglSwapBuffers (EGL_BAD_ALLOC spam, KDE bko#480800 / NVIDIA #784)
# while rendering stays correct. Silence that category; rendering is fine
# either way. Bare-category rule on purpose: "qt.qpa.wayland.*=false" does
# NOT match the bare category (verified), so it would not suppress this.
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.wayland=false")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QSplitter,
    QStatusBar,
    QTabWidget,
)

from geometry_view import GeometryPanel
from ifc_import import import_slabs
from project_io import load_project, save_project
from reinf_view import ReinforcementPanel
from results_view import ResultsPanel, calculate_and_show
from view_3d import Scene3D


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("bar-calc — RC rebar take-off")
        self.resize(1100, 800)

        self.geometry_panel = GeometryPanel(self)
        self.reinf_panel = ReinforcementPanel(self)
        self.results_panel = ResultsPanel(self)
        self.view_3d = Scene3D(self)

        # Two-panel layout: Geometry/3D left, Reinforcement/Results right.
        # The right pane defaults to 1/4 of the window width; the border is
        # drag-resizable (default QSplitter handle, panes collapsible).
        self._left_tabs = QTabWidget()
        self._left_tabs.addTab(self.geometry_panel, "Geometry")
        self._left_tabs.addTab(self.view_3d, "3D")
        self._right_tabs = QTabWidget()
        self._right_tabs.addTab(self.reinf_panel, "Reinforcement")
        self._right_tabs.addTab(self.results_panel, "Results")
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self._left_tabs)
        splitter.addWidget(self._right_tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([3, 1])
        self.setCentralWidget(splitter)
        # The 3D scene rebuilds only when the 3D tab is visible or opened;
        # edits while on other tabs just mark it dirty (the lag fix).
        self._scene_dirty = False
        self._pending_scene: tuple | None = None
        self._left_tabs.currentChanged.connect(self._on_tab_changed)

        self.setStatusBar(QStatusBar(self))
        self._error_label = QLabel("")
        self.statusBar().addWidget(self._error_label)
        self._project_path: str | None = None

        self.geometry_panel.canvas.changed.connect(self._on_geometry_changed)
        self.reinf_panel.changed.connect(self._on_reinf_changed)
        self._syncing_reinf = False
        self._on_geometry_changed()

        file_menu = self.menuBar().addMenu("&File")
        new_action = file_menu.addAction("&New")
        new_action.triggered.connect(self._new_project)
        open_action = file_menu.addAction("&Open project…")
        open_action.triggered.connect(self._open_project)
        save_action = file_menu.addAction("&Save project…")
        save_action.triggered.connect(self._save_project)
        ifc_action = file_menu.addAction("Import &IFC slab…")
        ifc_action.triggered.connect(self._import_ifc)
        export_action = file_menu.addAction("Export &schedule…")
        export_action.triggered.connect(
            lambda: self._right_tabs.setCurrentWidget(self.results_panel))

    # ------------------------------------------------------------- actions

    def _on_geometry_changed(self) -> None:
        try:
            slab = self.geometry_panel.get_slab()
        except ValueError as exc:
            self.reinf_panel.set_slab(None)
            self.view_3d.clear_scene()
            self._scene_dirty = False
            self._pending_scene = None
            self._error_label.setText(str(exc))
            return
        self._error_label.clear()
        self._syncing_reinf = True
        self.reinf_panel.set_slab(slab)
        self._syncing_reinf = False
        self._recalculate(slab)

    def _on_reinf_changed(self) -> None:
        """Mesh edits refresh Results and 3D the same way geometry edits do."""
        if self._syncing_reinf:
            return
        try:
            slab = self.geometry_panel.get_slab()
        except ValueError:
            return
        self._recalculate(slab)

    def _recalculate(self, slab) -> None:
        meshes = self.reinf_panel.meshes
        if not meshes:
            self.results_panel.clear()
            self.view_3d.clear_scene()
            self._scene_dirty = False
            self._pending_scene = None
            return
        result = calculate_and_show(slab, meshes, self.results_panel)
        self._pending_scene = (slab, meshes, result)
        self._scene_dirty = True
        if self._left_tabs.currentWidget() is self.view_3d:
            self._flush_scene()

    def _flush_scene(self) -> None:
        """Rebuild the 3D scene from the pending calculation (once)."""
        if not self._scene_dirty or self._pending_scene is None:
            return
        self._scene_dirty = False
        slab, meshes, result = self._pending_scene
        try:
            self.view_3d.set_scene(slab, meshes, result)
        except (ValueError, RuntimeError) as exc:
            self.view_3d.clear_scene()
            self._error_label.setText(f"3D view: {exc}")

    def _on_tab_changed(self, index: int) -> None:
        if index == self._left_tabs.indexOf(self.view_3d):
            self._flush_scene()

    def _new_project(self) -> None:
        self.geometry_panel.canvas.set_points([])
        self.reinf_panel.set_slab(None)
        self.results_panel.clear()
        self.view_3d.clear_scene()
        self._scene_dirty = False
        self._pending_scene = None
        self._error_label.clear()
        self._project_path = None
        self.setWindowTitle("bar-calc — RC rebar take-off")

    def _open_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open project", "", "JSON project (*.json);;All files (*)"
        )
        if not path:
            return
        try:
            slab, meshes = load_project(path)
        except RuntimeError as exc:
            self._error_label.setText(str(exc))
            return
        self.geometry_panel.set_slab(slab)
        self.reinf_panel.set_meshes(meshes)
        self._project_path = path
        self.setWindowTitle(f"bar-calc — {Path(path).name}")
        self._error_label.clear()

    def _save_project(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save project", "",
            "JSON project (*.json);;All files (*)",
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            slab = self.geometry_panel.get_slab()
        except ValueError as exc:
            self._error_label.setText(f"Cannot save: {exc}")
            return
        try:
            save_project(path, slab, self.reinf_panel.meshes)
        except RuntimeError as exc:
            self._error_label.setText(str(exc))
            return
        self._project_path = path
        self.setWindowTitle(f"bar-calc — {Path(path).name}")
        self.statusBar().showMessage(f"Saved {path}", 5000)

    def _import_ifc(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import IFC slab", "", "IFC files (*.ifc);;All files (*)"
        )
        if not path:
            return
        try:
            slabs = import_slabs(path)
        except (OSError, RuntimeError, ValueError) as exc:
            self._error_label.setText(f"IFC import: {exc}")
            return
        if len(slabs) == 1:
            name, slab = slabs[0]
        else:
            names = [name for name, _ in slabs]
            choice, ok = QInputDialog.getItem(
                self, "Import IFC slab", "Which slab?", names, 0, False
            )
            if not ok:
                return
            name, slab = slabs[names.index(choice)]
        self.geometry_panel.set_slab(slab)
        self._project_path = None
        self.setWindowTitle("bar-calc — RC rebar take-off")
        self.statusBar().showMessage(f"Imported slab '{name}'", 5000)


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
