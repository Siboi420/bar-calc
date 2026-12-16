"""Reinforcement tab: editable bar library + mesh table with live preview.

The mesh table is the source of truth; rows are parsed into ``model.Mesh``
on demand. Bar combos reference library entries by index so library edits
propagate to every mesh row.

The mesh table is a collapsible tree: the top-level entry per mesh shows
only its ID/number; every column variable (Direction, Bar, Mode, Spacing,
Cover, Side, Layer, Hook, Bend 2, Extend, Laps) lives in a detail child
row that is collapsed by default. Collapsed rows still carry their values —
the calculation reads them back from the detail cells.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from calc import calculate_bars
from model import BarType, Mesh, Slab, default_bar_library
from units import m_to_mm, mm_to_m

LIBRARY_COLUMNS = ["Name", "Diameter (mm)", "Unit mass kg/m (blank = auto)", "Colour"]
MESH_COLUMNS = ["Direction", "Bar", "Mode", "Spacing (mm) / No. bars", "Cover (mm)",
                "Side", "Layer", "Hook (deg)", "Hook len (mm)",
                "Bend 2 (deg)", "Bend 2 len (mm)", "Extend (mm)", "Laps"]
MODE_SPACING = "Spacing"
MODE_COUNT = "No. bars"


def _opt_float(text: str) -> float | None:
    text = text.strip()
    return None if text == "" else float(text)


def _mesh_item(table: QTreeWidget, row: int) -> QTreeWidgetItem | None:
    """Top-level (mesh ID) item at ``row``; None when out of range."""
    return table.topLevelItem(row) if 0 <= row < table.topLevelItemCount() else None


def _mesh_detail_item(table: QTreeWidget, row: int) -> QTreeWidgetItem | None:
    """The collapsed detail child of mesh row ``row`` — it holds every column
    variable of the row; the top-level item shows only the mesh ID.
    None when out of range."""
    parent = _mesh_item(table, row)
    return parent.child(0) if parent is not None and parent.childCount() else None


def _cell_text(table: QTreeWidget, row: int, column: int) -> str:
    item = _mesh_detail_item(table, row)
    return item.text(column) if item is not None else ""


def _mesh_combo(table: QTreeWidget, row: int) -> QComboBox | None:
    item = _mesh_detail_item(table, row)
    widget = table.itemWidget(item, 1) if item is not None else None
    return widget if isinstance(widget, QComboBox) else None


def _cell_combo_text(table: QTreeWidget, row: int, column: int) -> str:
    """Current text of a cell-widget combo; empty when the cell has no combo."""
    item = _mesh_detail_item(table, row)
    widget = table.itemWidget(item, column) if item is not None else None
    return widget.currentText() if isinstance(widget, QComboBox) else ""


class ReinforcementPanel(QWidget):
    changed = Signal()
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._library: list[BarType] = default_bar_library()
        self._slab: Slab | None = None
        self._updating = False

        # ---- bar library editor
        self._lib_table = QTableWidget(0, len(LIBRARY_COLUMNS))
        self._lib_table.setHorizontalHeaderLabels(LIBRARY_COLUMNS)
        self._lib_table.cellChanged.connect(self._on_library_changed)
        lib_row = QHBoxLayout()
        add_bar = QPushButton("Add size")
        add_bar.clicked.connect(self._add_bar)
        remove_bar = QPushButton("Remove size")
        remove_bar.clicked.connect(self._remove_bar)
        lib_row.addWidget(QLabel("Bar library"))
        lib_row.addWidget(add_bar)
        lib_row.addWidget(remove_bar)
        lib_row.addStretch(1)

        # ---- mesh table (collapsible: the mesh row shows only the ID;
        # every column variable lives in a detail child row, collapsed
        # by default)
        self._mesh_table = QTreeWidget()
        self._mesh_table.setHeaderLabels(MESH_COLUMNS)
        self._mesh_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                         | QAbstractItemView.EditTrigger.SelectedClicked)
        self._mesh_table.itemChanged.connect(self._on_mesh_changed)
        mesh_row = QHBoxLayout()
        for label, slot in (("Add mesh", self._add_mesh_row),
                            ("Duplicate", self._duplicate_mesh),
                            ("Remove", self._remove_mesh)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            mesh_row.addWidget(button)
        mesh_row.addStretch(1)

        self._preview_label = QLabel("Draw the slab geometry first.")
        self._preview_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addLayout(lib_row)
        layout.addWidget(self._lib_table)
        layout.addLayout(mesh_row)
        layout.addWidget(self._mesh_table, stretch=1)
        layout.addWidget(self._preview_label)

        self._fill_library_table()

    # ------------------------------------------------------------- library

    def _fill_library_table(self) -> None:
        self._updating = True
        self._lib_table.setRowCount(len(self._library))
        for row, bar in enumerate(self._library):
            self._lib_table.setItem(row, 0, QTableWidgetItem(bar.name))
            self._lib_table.setItem(row, 1, QTableWidgetItem(f"{bar.diameter_mm:g}"))
            mass = "" if bar.unit_mass_kg_per_m is None else f"{bar.unit_mass_kg_per_m:g}"
            self._lib_table.setItem(row, 2, QTableWidgetItem(mass))
            self._lib_table.setItem(row, 3, QTableWidgetItem(bar.colour))
        self._updating = False
        self._refresh_mesh_bars()

    def _add_bar(self) -> None:
        self._library.append(BarType(name=f"D{len(self._library) + 6}", diameter_mm=0.0))
        self._fill_library_table()

    def _remove_bar(self) -> None:
        row = self._lib_table.currentRow()
        if row < 0:
            return
        del self._library[row]
        self._fill_library_table()

    def _on_library_changed(self, row: int, column: int) -> None:
        if self._updating or row >= len(self._library):
            return
        name_item = self._lib_table.item(row, 0)
        dia_item = self._lib_table.item(row, 1)
        mass_item = self._lib_table.item(row, 2)
        colour_item = self._lib_table.item(row, 3)
        if name_item is None or dia_item is None:
            return
        try:
            diameter_mm = float(dia_item.text())
            override = _opt_float(mass_item.text() if mass_item else "")
            if diameter_mm <= 0.0:
                raise ValueError("diameter must be positive")
        except ValueError:
            self._preview_label.setText("Invalid library entry: diameter/unit mass.")
            return
        self._library[row] = BarType(
            name=name_item.text(),
            diameter_mm=diameter_mm,
            unit_mass_kg_per_m=override,
            colour=colour_item.text() if colour_item else "#1f77b4",
        )
        self._fill_library_table()
        self.preview()

    @property
    def library(self) -> list[BarType]:
        return list(self._library)

    # -------------------------------------------------------------- meshes

    def _meshes(self) -> list[Mesh]:
        meshes: list[Mesh] = []
        for row in range(self._mesh_table.topLevelItemCount()):
            combo = _mesh_combo(self._mesh_table, row)
            bar_index = combo.currentData() if combo is not None else None
            if bar_index is None or bar_index >= len(self._library):
                raise ValueError(f"Row {row + 1}: no valid bar selected.")
            direction = (_cell_combo_text(self._mesh_table, row, 0) or "X").strip().upper()
            mode = _cell_combo_text(self._mesh_table, row, 2)
            value_mm = float(_cell_text(self._mesh_table, row, 3))
            cover_mm = _opt_float(_cell_text(self._mesh_table, row, 4))
            side = (_cell_combo_text(self._mesh_table, row, 5) or "bottom").strip().lower()
            layer = int(float(_cell_text(self._mesh_table, row, 6) or "0"))
            hook = _opt_float(_cell_text(self._mesh_table, row, 7))
            hook_len_mm = _opt_float(_cell_text(self._mesh_table, row, 8))
            bend2 = _opt_float(_cell_text(self._mesh_table, row, 9))
            bend2_len_mm = _opt_float(_cell_text(self._mesh_table, row, 10))
            extend_mm = float(_cell_text(self._mesh_table, row, 11) or "0")
            laps = int(float(_cell_text(self._mesh_table, row, 12) or "0"))
            meshes.append(Mesh(
                direction=direction,
                bar_type=self._library[bar_index],
                spacing_m=mm_to_m(value_mm),
                n_bars=None if mode != MODE_COUNT else round(value_mm),
                cover_m=None if cover_mm is None else mm_to_m(cover_mm),
                layer_side=side,
                layer_index=layer,
                hook_angle_deg=None if hook is None else int(hook),
                hook_length_m=None if hook_len_mm is None else mm_to_m(hook_len_mm),
                bend2_angle_deg=None if bend2 is None else int(bend2),
                bend2_length_m=None if bend2_len_mm is None else mm_to_m(bend2_len_mm),
                extend_into_support_m=mm_to_m(extend_mm),
                lap=laps,
            ))
        return meshes

    def _on_mesh_changed(self, _item, _column) -> None:
        if self._updating:
            return
        self.preview()

    def _add_mesh_row(self) -> None:
        self._append_mesh_row(Mesh(direction="X", bar_type=self._library[0],
                                   spacing_m=mm_to_m(150.0)))

    def _current_mesh_row(self) -> int:
        """Top-level row index of the current selection (-1 when none);
        a selected detail child resolves to its mesh row."""
        current = self._mesh_table.currentItem()
        if current is None:
            return -1
        parent = current.parent()
        if parent is not None:
            current = parent
        return self._mesh_table.indexOfTopLevelItem(current)

    def _duplicate_mesh(self) -> None:
        row = self._current_mesh_row()
        if row < 0:
            return
        try:
            meshes = self._meshes()
        except ValueError:
            return
        self._append_mesh_row(meshes[row])

    def set_meshes(self, meshes: list[Mesh]) -> None:
        """Replace all mesh layers (used when opening a project file).
        Unknown bar types are added to the library so nothing is lost."""
        known = {bar.name for bar in self._library}
        for mesh in meshes:
            if mesh.bar_type.name not in known:
                self._library.append(mesh.bar_type)
                known.add(mesh.bar_type.name)
        self._fill_library_table()
        self._mesh_table.clear()
        for mesh in meshes:
            self._append_mesh_row(mesh)

    def _remove_mesh(self) -> None:
        row = self._current_mesh_row()
        if row >= 0:
            self._mesh_table.takeTopLevelItem(row)
            self.preview()

    def _append_mesh_row(self, mesh: Mesh) -> None:
        self._updating = True
        parent = QTreeWidgetItem([str(self._mesh_table.topLevelItemCount() + 1)])
        self._mesh_table.addTopLevelItem(parent)
        detail = QTreeWidgetItem()
        parent.addChild(detail)
        parent.setExpanded(False)          # collapsed: only the mesh ID shows
        dir_combo = QComboBox()
        dir_combo.addItems(("X", "Y"))
        idx = dir_combo.findText(mesh.direction)
        dir_combo.setCurrentIndex(max(idx, 0))
        dir_combo.currentIndexChanged.connect(lambda _: self.preview())
        self._mesh_table.setItemWidget(detail, 0, dir_combo)
        combo = QComboBox()
        for index, bar in enumerate(self._library):
            combo.addItem(bar.name, index)
        # Match by name+diameter: BarType equality also compares colour, which
        # differs between hand-built bars and library entries.
        match = next(
            (i for i, b in enumerate(self._library)
             if b.name == mesh.bar_type.name
             and b.diameter_mm == mesh.bar_type.diameter_mm),
            None,
        )
        combo.setCurrentIndex(match if match is not None else 0)
        combo.currentIndexChanged.connect(lambda _: self.preview())
        self._mesh_table.setItemWidget(detail, 1, combo)
        mode_combo = QComboBox()
        mode_combo.addItems((MODE_SPACING, MODE_COUNT))
        mode_combo.setCurrentIndex(1 if mesh.n_bars else 0)
        mode_combo.currentIndexChanged.connect(lambda _: self.preview())
        self._mesh_table.setItemWidget(detail, 2, mode_combo)
        value_text = str(mesh.n_bars) if mesh.n_bars else f"{m_to_mm(mesh.spacing_m):g}"
        detail.setText(3, value_text)
        cover = "" if mesh.cover_m is None else f"{m_to_mm(mesh.cover_m):g}"
        detail.setText(4, cover)
        side_combo = QComboBox()
        side_combo.addItems(("bottom", "top"))
        idx = side_combo.findText(mesh.layer_side)
        side_combo.setCurrentIndex(max(idx, 0))
        side_combo.currentIndexChanged.connect(lambda _: self.preview())
        self._mesh_table.setItemWidget(detail, 5, side_combo)
        detail.setText(6, str(mesh.layer_index))
        hook = "" if mesh.hook_angle_deg is None else str(mesh.hook_angle_deg)
        detail.setText(7, hook)
        hook_len = "" if mesh.hook_length_m is None else f"{m_to_mm(mesh.hook_length_m):g}"
        detail.setText(8, hook_len)
        bend2 = "" if mesh.bend2_angle_deg is None else str(mesh.bend2_angle_deg)
        detail.setText(9, bend2)
        bend2_len = "" if mesh.bend2_length_m is None else f"{m_to_mm(mesh.bend2_length_m):g}"
        detail.setText(10, bend2_len)
        detail.setText(11, f"{m_to_mm(mesh.extend_into_support_m):g}")
        detail.setText(12, str(mesh.lap))
        self._updating = False
        self.preview()

    def _refresh_mesh_bars(self) -> None:
        for row in range(self._mesh_table.topLevelItemCount()):
            combo = _mesh_combo(self._mesh_table, row)
            if combo is None:
                continue
            current_name = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            for index, bar in enumerate(self._library):
                combo.addItem(bar.name, index)
            names = [bar.name for bar in self._library]
            combo.setCurrentIndex(names.index(current_name) if current_name in names else 0)
            combo.blockSignals(False)

    # ------------------------------------------------------------- preview

    def set_slab(self, slab: Slab | None) -> None:
        self._slab = slab
        self.preview()

    def preview(self) -> None:
        if self._slab is None:
            self._preview_label.setText("Draw the slab geometry first.")
            return
        try:
            meshes = self._meshes()
        except ValueError as exc:
            self._preview_label.setText(f"Invalid mesh input: {exc}")
            return
        if not meshes:
            self._preview_label.setText("No meshes yet — add one above.")
            self.changed.emit()
            return
        result = calculate_bars(self._slab, meshes)
        lines = []
        for sub in result.subtotals:
            mesh = meshes[sub.mesh_index]
            spacing_note = ""
            if mesh.n_bars:
                spacing_note = f", derived spacing {m_to_mm(sub.effective_spacing_m):g} mm"
            lines.append(
                f"Mesh {sub.mesh_index + 1} ({mesh.direction}, {mesh.bar_type.name}, "
                f"{mesh.layer_side}/{mesh.layer_index}{spacing_note}): {sub.bar_count} bars, "
                f"{sub.total_weight_kg:.1f} kg"
            )
        lines.append(f"Total: {result.grand_total_length_m:.2f} m, "
                     f"{result.grand_total_weight_kg:.1f} kg")
        self._preview_label.setText("\n".join(lines))
        self.changed.emit()

    @property
    def meshes(self) -> list[Mesh]:
        return self._meshes()
