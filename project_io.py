"""JSON project files: slab footprint plus mesh layers, SI units throughout."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from model import BarType, Mesh, Slab

PROJECT_VERSION = 7          # v7: Mesh.colour; v1-v6 load with None
SUPPORTED_VERSIONS = (1, 2, 3, 4, 5, 6, 7)


def save_project(path: str, slab: Slab, meshes: list[Mesh]) -> None:
    """Write the project as JSON. Raises RuntimeError on any I/O failure."""
    payload = {
        "version": PROJECT_VERSION,
        "slab": {
            "points_m": [list(point) for point in slab.points_m],
            "thickness_m": slab.thickness_m,
            "cover_bottom_m": slab.cover_bottom_m,
            "cover_top_m": slab.cover_top_m,
            "slope_run_m": slab.slope_run_m,
            "slope_start_m": slab.slope_start_m,
        },
        "meshes": [asdict(mesh) for mesh in meshes],
    }
    try:
        Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Could not write project file {path}: {exc}") from exc


def load_project(path: str) -> tuple[Slab, list[Mesh]]:
    """Read a JSON project file. Raises RuntimeError for missing/invalid files."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise RuntimeError(f"Could not read project file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{path} is not valid JSON: {exc}") from exc

    try:
        return parse_project(payload)
    except RuntimeError as exc:
        raise RuntimeError(f"{path}: {exc}") from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"{path} has an unexpected structure: {exc}") from exc


def parse_project(payload: dict) -> tuple[Slab, list[Mesh]]:
    """Project payload (already decoded) -> Slab and meshes.

    Raises RuntimeError for an unsupported version or an unexpected shape.
    """
    if payload.get("version") not in SUPPORTED_VERSIONS:
        raise RuntimeError(
            f"Unsupported project version: {payload.get('version')!r} "
            f"(expected one of {SUPPORTED_VERSIONS})"
        )
    try:
        slab_data = payload["slab"]
        slab = Slab(
            points_m=[(float(point[0]), float(point[1])) for point in slab_data["points_m"]],
            thickness_m=float(slab_data["thickness_m"]),
            cover_bottom_m=float(slab_data["cover_bottom_m"]),
            cover_top_m=float(slab_data["cover_top_m"]),
            slope_run_m=(float(slab_data["slope_run_m"])
                         if slab_data.get("slope_run_m") is not None else None),
            slope_start_m=(float(slab_data["slope_start_m"])
                           if slab_data.get("slope_start_m") is not None else None),
        )
        meshes: list[Mesh] = []
        for data in payload["meshes"]:
            data = dict(data)  # do not mutate the caller's payload
            bar_type = BarType(**data.pop("bar_type"))
            meshes.append(Mesh(bar_type=bar_type, **data))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"unexpected project structure: {exc}") from exc
    return slab, meshes
