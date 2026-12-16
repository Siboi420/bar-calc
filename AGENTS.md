# AGENTS.md — bar-calc

RC rebar take-off tool: draw/import a slab footprint, lay out mesh layers, get a
cut-length schedule (CSV/XLSX) and a 3D preview. Desktop app is PySide6; the
calculation core is pure Python (shapely + numpy) and CLI-testable.

## How to run

- Python env: `.venv/bin/python` (3.12). Never system python.
- CLI (Case-1 acceptance take-off): `.venv/bin/python cli.py`
- GUI: `.venv/bin/python main_window.py`
- IFC import sample: `samples/slab.ifc` (used by tests/test_calc.py)

## How to verify

- Tests (GUI runs offscreen, no display needed):
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` → currently 30 passed
- Lint: `.venv/bin/ruff check .`
- Acceptance numbers (Case-1: 6.0 × 4.0 m slab, t=150, covers 25, d10@150 both
  directions): **318.650 m / 196.46 kg**, area 24.00 m². These exact values are
  asserted in tests/test_gui.py — never "fix" them.

## Module map

| File | Role |
|------|------|
| model.py | Domain dataclasses (Slab, Mesh, BarType, CalculationResult) |
| units.py | mm↔m conversion — the ONLY place conversions happen |
| calc.py | Rebar length/weight pipeline (inward buffer, centrelines, clips, hooks) |
| geometry_view.py | Geometry tab: interactive plan canvas + slab params |
| reinf_view.py | Reinforcement tab: bar library + mesh table |
| results_view.py | Results tab: schedule table + CSV/XLSX export |
| view_3d.py | 3D tab: pyvista scene in Qt |
| ifc_import.py | Read-only IfcSlab footprint recovery |
| project_io.py | JSON save/load (SI units, PROJECT_VERSION = 1) |
| export.py | CSV/XLSX writers (openpyxl) |
| main_window.py | QMainWindow tabs + File menu |
| cli.py | CLI entry + `case1_inputs()` shared with tests |

## Conventions

- Internal computation is SI (metres, kg). The UI speaks mm. All conversion at
  the units.py boundary only — never scatter `*1000`/`/1000` elsewhere.
  Bar diameters are the exception: catalogued in mm (model.py docstring).
- Every rebar segment from a clipped centreline is one bar — no bounding boxes,
  keep short stubs (L-shaped slabs yield multiple lengths per direction).
- Flat layout: modules import each other by bare name (conftest.py puts the
  root on sys.path). No package structure, no setup.py.
- `shortcut:` comments mark deliberate deferrals (see view_3d.py) — keep the form.

## Geometry canvas specifics

- Scene units are metres; 100 mm snap grid; overlay geometry (edges, handles,
  crosshair, dimension line) is drawn in device pixels in `drawForeground` via
  `painter.worldTransform()` so it stays constant-size at any zoom.
- Hit radius is pixel-based: `HIT_RADIUS_PX / transform().m11()` in scene units.
- Grid is LOD: `_grid_step()` doubles the step until each axis has at most
  `MAX_GRID_LINES` (300) lines, so zoomed-out repaints stay ~1-2 ms instead of
  70-150 ms. Don't remove the cap — it was the viewport-lag fix.
- Tests issue synthetic mouse events at 20 px/m (`_canvas_with_points`); the
  docstring there explains the pixel-rounding budget.
- Undo history: canvas edits only; `set_points()` (import/load) clears it.

## Git

- Repo initialised 2026-12-16; history starts at baseline commit `e2534b5`
  (there is nothing before it). Commit after each finished run with
  `git -c user.name=... -c user.email=...` if git identity is unset; keep the
  tree clean at the end.