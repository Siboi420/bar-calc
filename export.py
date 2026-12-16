"""Schedule export: CSV and XLSX (openpyxl) from a CalculationResult."""
from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from model import CalculationResult, Mesh

SCHEDULE_HEADER = ["Mark", "Bar", "Diameter (mm)", "Cut length (m)",
                   "Quantity", "Total length (m)", "Total weight (kg)"]


def _schedule_rows(result: CalculationResult) -> list[list[object]]:
    return [
        [row.mark, row.bar_type_name, row.diameter_mm, row.cutting_length_m,
         row.quantity, row.total_length_m, row.total_weight_kg]
        for row in result.rows
    ]


def write_csv(path: str | Path, result: CalculationResult) -> None:
    try:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(SCHEDULE_HEADER)
            writer.writerows(_schedule_rows(result))
            writer.writerow([])
            writer.writerow(["Grand total length (m)", f"{result.grand_total_length_m:.3f}"])
            writer.writerow(["Grand total weight (kg)", f"{result.grand_total_weight_kg:.2f}"])
            writer.writerow(["Slab area (m2)", f"{result.slab_area_m2:.2f}"])
            writer.writerow(["Reinforcement (kg/m2)",
                             f"{result.reinforcement_ratio_kg_per_m2:.2f}"])
    except OSError as exc:
        raise RuntimeError(f"Cannot write CSV to {path}: {exc}") from exc


def write_xlsx(path: str | Path, result: CalculationResult,
               meshes: list[Mesh] | None = None) -> None:
    workbook = Workbook()
    default_sheet = workbook.active
    assert default_sheet is not None
    summary: Worksheet = default_sheet
    summary.title = "Summary"
    summary.append(["Slab area (m2)", result.slab_area_m2])
    summary.append(["Grand total length (m)", result.grand_total_length_m])
    summary.append(["Grand total weight (kg)", result.grand_total_weight_kg])
    summary.append(["Reinforcement ratio (kg/m2)", result.reinforcement_ratio_kg_per_m2])

    schedule = workbook.create_sheet("Schedule")
    schedule.append(SCHEDULE_HEADER)
    for row in _schedule_rows(result):
        schedule.append(row)

    per_bar = workbook.create_sheet("Per-bar")
    per_bar.append(["Mark", "Mesh", "Direction", "Bar", "Z (m)",
                    "Plan length (m)", "Cutting length (m)", "Weight (kg)"])
    for bar in result.instances:
        per_bar.append([bar.mark, bar.mesh_index + 1, bar.direction,
                        bar.bar_type.name, bar.z_m, bar.plan_length_m,
                        bar.cutting_length_m, bar.weight_kg])

    if meshes is not None:
        mesh_sheet = workbook.create_sheet("Meshes")
        mesh_sheet.append(["Mesh", "Direction", "Bar", "Spacing (mm)", "Side",
                           "Layer", "Hook (deg)", "Laps"])
        for index, mesh in enumerate(meshes):
            mesh_sheet.append([
                index + 1, mesh.direction, mesh.bar_type.name,
                mesh.spacing_m * 1000.0, mesh.layer_side, mesh.layer_index,
                mesh.hook_angle_deg if mesh.hook_angle_deg is not None else "",
                mesh.lap,
            ])

    workbook.save(path)
