"""Results tab: bar schedule table, per-mesh subtotals, grand totals, and
CSV/XLSX export."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from calc import calculate_bars
from export import write_csv, write_xlsx
from model import CalculationResult, Mesh, Slab

SCHEDULE_COLUMNS = ["Mark", "Bar", "Diameter (mm)", "Cut length (m)",
                    "Quantity", "Total length (m)", "Total weight (kg)"]


class ResultsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._result: CalculationResult | None = None
        self._meshes: list[Mesh] = []

        self._schedule_table = QTableWidget(0, len(SCHEDULE_COLUMNS))
        self._schedule_table.setHorizontalHeaderLabels(SCHEDULE_COLUMNS)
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
        self._schedule_table.setRowCount(len(result.rows))
        for row, item in enumerate(result.rows):
            values = [item.mark, item.bar_type_name, f"{item.diameter_mm:g}",
                      f"{item.cutting_length_m:.3f}", str(item.quantity),
                      f"{item.total_length_m:.2f}", f"{item.total_weight_kg:.2f}"]
            for column, text in enumerate(values):
                self._schedule_table.setItem(row, column, QTableWidgetItem(text))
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
        self._schedule_table.setRowCount(0)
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
