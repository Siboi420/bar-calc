"""Round-trip test: CSV and XLSX export from the Case-1 result."""
import csv

from openpyxl import load_workbook

import export
from calc import calculate_bars
from cli import case1_inputs


def test_csv_and_xlsx_roundtrip(tmp_path):
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)

    csv_path = tmp_path / "schedule.csv"
    export.write_csv(csv_path, result)
    with open(csv_path, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == export.SCHEDULE_HEADER
    assert len(result.rows) == 2
    data_rows = [r for r in rows[1:] if r and r[0].startswith("B")]
    assert len(data_rows) == 2
    total_line = next(r for r in rows if r and r[0] == "Grand total length (m)")
    assert abs(float(total_line[1]) - 318.650) < 1e-3

    xlsx_path = tmp_path / "schedule.xlsx"
    export.write_xlsx(xlsx_path, result, meshes)
    workbook = load_workbook(xlsx_path)
    assert workbook.sheetnames == ["Summary", "Schedule", "Per-bar", "Meshes"]
    schedule = workbook["Schedule"]
    assert schedule.max_row == 1 + len(result.rows)
    per_bar = workbook["Per-bar"]
    assert per_bar.max_row == 1 + len(result.instances)

