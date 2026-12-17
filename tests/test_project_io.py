"""Round-trip test: save a project, load it back, compare field by field."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model import BarType, Mesh, Slab
from project_io import load_project, save_project


def _sample_project() -> tuple[Slab, list[Mesh]]:
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.15, cover_bottom_m=0.025, cover_top_m=0.025)
    d10 = BarType(name="D10", diameter_mm=10.0)
    meshes = [
        Mesh(direction="X", bar_type=d10, spacing_m=0.150, colour="#ff0000"),
        Mesh(direction="Y", bar_type=BarType(name="D8", diameter_mm=8.0),
             spacing_m=0.200, layer_side="top", hook_angle_deg=135, lap=2, n_bars=30,
        hook_length_m=0.050, bend2_angle_deg=90, bend2_length_m=0.040),
    ]
    return slab, meshes


def test_round_trip_preserves_every_field(tmp_path: Path) -> None:
    slab, meshes = _sample_project()
    path = tmp_path / "project.json"
    save_project(str(path), slab, meshes)

    loaded_slab, loaded_meshes = load_project(str(path))

    assert loaded_slab.points_m == slab.points_m
    assert loaded_slab.thickness_m == pytest.approx(slab.thickness_m)
    assert loaded_slab.cover_bottom_m == pytest.approx(slab.cover_bottom_m)
    assert loaded_slab.cover_top_m == pytest.approx(slab.cover_top_m)
    assert loaded_slab.slope_run_m is None
    assert len(loaded_meshes) == len(meshes)
    for original, restored in zip(meshes, loaded_meshes, strict=True):
        assert restored.direction == original.direction
        assert restored.bar_type.name == original.bar_type.name
        assert restored.bar_type.diameter_mm == pytest.approx(original.bar_type.diameter_mm)
        assert restored.spacing_m == pytest.approx(original.spacing_m)
        assert restored.layer_side == original.layer_side
        assert restored.hook_angle_deg == original.hook_angle_deg
        assert restored.lap == original.lap
        assert restored.n_bars == original.n_bars
        assert restored.hook_length_m == pytest.approx(original.hook_length_m)
        assert restored.bend2_angle_deg == original.bend2_angle_deg
        assert restored.bend2_length_m == pytest.approx(original.bend2_length_m)
        assert restored.colour == original.colour


def test_v1_files_load_with_n_bars_none(tmp_path: Path) -> None:
    """Version-1 files (no n_bars key) still load; meshes get n_bars=None."""
    payload = {
        "version": 1,
        "slab": {"points_m": [[0.0, 0.0], [6.0, 0.0], [6.0, 4.0], [0.0, 4.0]],
                 "thickness_m": 0.15,
                 "cover_bottom_m": 0.025, "cover_top_m": 0.025},
        "meshes": [{"direction": "X", "spacing_m": 0.15, "cover_m": None,
                    "layer_side": "bottom", "layer_index": 0, "hook_angle_deg": None,
                    "extend_into_support_m": 0.0, "lap": 0,
                    "bar_type": {"name": "D10", "diameter_mm": 10.0,
                                 "unit_mass_kg_per_m": None, "colour": "#1f77b4"}}],
    }
    path = tmp_path / "v1.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    _slab, meshes = load_project(str(path))
    assert len(meshes) == 1
    assert meshes[0].n_bars is None
    assert meshes[0].hook_length_m is None
    assert meshes[0].bend2_angle_deg is None
    assert meshes[0].bend2_length_m is None


def test_round_trip_preserves_slope_run(tmp_path: Path) -> None:
    """v5 saves Slab.slope_run_m; a sloped footing survives save/load."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.30, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.4)
    path = tmp_path / "sloped.json"
    save_project(str(path), slab, [])
    loaded_slab, loaded_meshes = load_project(str(path))
    assert loaded_slab.slope_run_m == pytest.approx(0.4)
    assert loaded_meshes == []


def test_v4_files_load_with_slope_run_none(tmp_path: Path) -> None:
    """Version-4 files (no slope_run_m key) still load; slope_run_m=None."""
    payload = {
        "version": 4,
        "slab": {"points_m": [[0.0, 0.0], [6.0, 0.0], [6.0, 4.0], [0.0, 4.0]],
                 "thickness_m": 0.15,
                 "cover_bottom_m": 0.025, "cover_top_m": 0.025},
        "meshes": [],
    }
    path = tmp_path / "v4.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    slab, meshes = load_project(str(path))
    assert slab.slope_run_m is None
    assert meshes == []


def test_missing_file_raises_runtime_error(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Could not read"):
        load_project(str(tmp_path / "nope.json"))


def test_invalid_json_raises_runtime_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        load_project(str(path))


def test_wrong_version_rejected(tmp_path: Path) -> None:
    path = tmp_path / "old.json"
    path.write_text('{"version": 99}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="Unsupported project version"):
        load_project(str(path))


def test_round_trip_preserves_slope_start(tmp_path: Path) -> None:
    """v6 saves Slab.slope_start_m; a part-sloped footing survives save/load."""
    slab = Slab(points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
                thickness_m=0.80, cover_bottom_m=0.05, cover_top_m=0.025,
                slope_run_m=0.4, slope_start_m=0.20)
    path = tmp_path / "part_sloped.json"
    save_project(str(path), slab, [])
    loaded_slab, _ = load_project(str(path))
    assert loaded_slab.slope_run_m == pytest.approx(0.4)
    assert loaded_slab.slope_start_m == pytest.approx(0.20)


def test_v5_files_load_with_slope_start_none(tmp_path: Path) -> None:
    """Version-5 files (no slope_start_m key) still load; slope_start_m=None."""
    payload = {
        "version": 5,
        "slab": {"points_m": [[0.0, 0.0], [6.0, 0.0], [6.0, 4.0], [0.0, 4.0]],
                 "thickness_m": 0.30,
                 "cover_bottom_m": 0.05, "cover_top_m": 0.025,
                 "slope_run_m": 0.4},
        "meshes": [],
    }
    path = tmp_path / "v5.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    slab, meshes = load_project(str(path))
    assert slab.slope_run_m == pytest.approx(0.4)
    assert slab.slope_start_m is None
    assert meshes == []
