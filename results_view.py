"""Results tab: bar schedule table, per-mesh subtotals, grand totals, and
CSV/XLSX export."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from calc import calculate_bars
from export import write_csv, write_xlsx
from model import CalculationResult, Mesh, Slab
from units import m_to_mm

SCHEDULE_COLUMNS = ["Mark", "Bar", "Diameter (mm)", "Cut length (m)",
                    "Quantity", "Total length (m)", "Total weight (kg)"]


class ResultsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._result: CalculationResult | None = None
        self._meshes: list[Mesh] = []

        # Collapsible schedule: one top-level entry per mark (collapsed by
        # default); expanding it lists the individual bars behind the mark.
        self._schedule_table = QTreeWidget()
        self._schedule_table.setHeaderLabels(SCHEDULE_COLUMNS)
        self._schedule_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        self._subtotal_label = QLabel("No calculation yet.")
        self._total_label = QLabel("")

        buttons = QHBoxLayout()
        csv_button = QPushButton("Export CSV…")
        csv_button.clicked.connect(self._export_csv)
        xlsx_button = QPushButton("Export XLSX…")
        xlsx_button.clicked.connect(self._export_xlsx)
        buttons.addWidget(csv_button)
        buttons.addWidget(xlsx_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addWidget(self._schedule_table, stretch=1)
        layout.addWidget(self._subtotal_label)
        layout.addWidget(self._total_label)
        layout.addLayout(buttons)

    # ------------------------------------------------------------- display

    def show_result(self, result: CalculationResult, meshes: list[Mesh]) -> None:
        self._result = result
        self._meshes = meshes
        self._schedule_table.clear()
        by_mark: dict[str, list] = {}
        for inst in result.instances:
            by_mark.setdefault(inst.mark, []).append(inst)
        for item in result.rows:
            parent = QTreeWidgetItem([
                item.mark, item.bar_type_name, f"{item.diameter_mm:g}",
                f"{item.cutting_length_m:.3f}", str(item.quantity),
                f"{item.total_length_m:.2f}", f"{item.total_weight_kg:.2f}"])
            for inst in by_mark.get(item.mark, []):
                # Bar position on the spacing axis (mm), so bars of one mark
                # can be told apart once expanded.
                pos_m = (inst.centreline_m[0][1] if inst.direction == "X"
                         else inst.centreline_m[0][0])
                child = QTreeWidgetItem([
                    f"@ {inst.direction} {m_to_mm(pos_m):g} mm",
                    inst.bar_type.name, f"{inst.bar_type.diameter_mm:g}",
                    f"{inst.cutting_length_m:.3f}", "1",
                    f"{inst.cutting_length_m:.2f}", f"{inst.weight_kg:.2f}"])
                parent.addChild(child)
            self._schedule_table.addTopLevelItem(parent)
        subtotal_lines = []
        for sub in result.subtotals:
            mesh = meshes[sub.mesh_index] if sub.mesh_index < len(meshes) else None
            label = (f"Mesh {sub.mesh_index + 1}"
                     f" ({mesh.direction}, {mesh.bar_type.name})" if mesh
                     else f"Mesh {sub.mesh_index + 1}")
            subtotal_lines.append(f"{label}: {sub.bar_count} bars, "
                                  f"{sub.total_length_m:.2f} m, {sub.total_weight_kg:.2f} kg")
        self._subtotal_label.setText("\n".join(subtotal_lines) or "No bars.")
        self._total_label.setText(
            f"Grand total: {result.grand_total_length_m:.2f} m / "
            f"{result.grand_total_weight_kg:.2f} kg | "
            f"area {result.slab_area_m2:.2f} m² | "
            f"{result.reinforcement_ratio_kg_per_m2:.2f} kg/m²"
        )

    def clear(self) -> None:
        self._result = None
        self._schedule_table.clear()
        self._subtotal_label.setText("No calculation yet.")
        self._total_label.setText("")

    # ------------------------------------------------------------- export

    def _export_csv(self) -> None:
        if self._result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "schedule.csv",
                                              "CSV files (*.csv)")
        if path:
            write_csv(path, self._result)

    def _export_xlsx(self) -> None:
        if self._result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export XLSX", "schedule.xlsx",
                                              "Excel files (*.xlsx)")
        if path:
            write_xlsx(path, self._result, self._meshes)


def calculate_and_show(slab: Slab, meshes: list[Mesh], panel: ResultsPanel) -> CalculationResult:
    """Run the take-off and refresh the Results tab. Shared by the main window."""
    result = calculate_bars(slab, meshes)
    panel.show_result(result, meshes)
    return result


__all__ = ["ResultsPanel", "calculate_and_show"]
