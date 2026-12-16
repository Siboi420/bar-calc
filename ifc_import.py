"""Read-only IFC import: recover slab footprint and thickness from IfcSlab.

Footprint recovery order per element:
  (a) profile of an IfcExtrudedAreaSolid (arbitrary closed or rectangle),
      transformed by its placement;
  (b) fallback: tessellate via ifcopenshell.geom and project the triangle
      union to XY (outer boundary only — holes are ignored);
  (c) otherwise a clear error naming the element and the reason.

Length units are read from the project unit assignment and converted to
metres. Nothing is written back to the IFC file.
"""
from __future__ import annotations

from typing import Any, cast

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.unit as unit_util
import numpy as np
from shapely import Polygon, unary_union

from model import Slab

DEFAULT_COVER_M = 0.025  # IFC carries no rebar cover; assume 25 mm both faces


def _length_unit_scale_m(ifc_file: ifcopenshell.file) -> float:
    """Metres per one unit of the project length unit (1.0 for METRE)."""
    try:
        unit = unit_util.get_project_unit(ifc_file, "LENGTHUNIT")
        if unit is None:
            return 1.0
        scale = float(unit_util.get_unit_scale(unit))
    except (IndexError, AttributeError, TypeError):
        return 1.0  # no readable unit assignment: assume metres
    return scale if scale > 0.0 else 1.0


def _placement_frame(placement) -> tuple[np.ndarray, np.ndarray]:
    """Origin and rotation (columns = local x, y, z axes) of an
    IfcAxis2Placement3D, defaulting to a global-aligned frame."""
    origin = np.zeros(3)
    if placement.Location is not None:
        origin = np.asarray(placement.Location.Coordinates, dtype=np.float64)
    z = np.asarray(placement.Axis.DirectionRatios, dtype=np.float64) \
        if placement.Axis is not None else np.array([0.0, 0.0, 1.0])
    z = z / np.linalg.norm(z)
    if placement.RefDirection is not None:
        x = np.asarray(placement.RefDirection.DirectionRatios, dtype=np.float64)
        x = x - np.dot(x, z) * z
        norm = np.linalg.norm(x)
        x = x / norm if norm > 1e-12 else np.array([1.0, 0.0, 0.0])
    else:
        x = np.array([1.0, 0.0, 0.0]) if abs(z[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    y = np.cross(z, x)
    return origin, np.column_stack([x, y, z])


def _profile_points_xy(profile, scale: float) -> list[tuple[float, float]] | None:
    """2D ring of an area profile in its own coordinate system, or None."""
    if profile.is_a("IfcArbitraryClosedProfileDef"):
        curve = profile.OuterCurve
        if curve is not None and curve.is_a("IfcPolyline"):
            return [(float(p.Coordinates[0]) * scale, float(p.Coordinates[1]) * scale)
                    for p in curve.Points]
        return None
    if profile.is_a("IfcRectangleProfileDef"):
        xdim = float(profile.XDim) * scale
        ydim = float(profile.YDim) * scale
        ox = oy = 0.0
        if profile.Position is not None:
            origin, _rot = _placement_frame(profile.Position)
            ox, oy = float(origin[0]), float(origin[1])
        return [(ox, oy), (ox + xdim, oy), (ox + xdim, oy + ydim), (ox, oy + ydim)]
    return None


def _footprint_from_extrusion(solid, scale: float) -> tuple[list[tuple[float, float]], float]:
    points_2d = _profile_points_xy(solid.SweptArea, scale)
    if points_2d is None or len(points_2d) < 3:
        raise ValueError("extruded solid has no readable closed profile")
    origin, rot = _placement_frame(solid.Position)
    pts3 = [origin + rot @ np.array([px, py, 0.0]) for px, py in points_2d]
    extrude_dir = np.asarray(solid.ExtrudedDirection.DirectionRatios, dtype=np.float64)
    depth = float(solid.Depth) * scale
    thickness = abs(depth) * float(np.linalg.norm(extrude_dir))
    ring = [(float(p[0]), float(p[1])) for p in pts3]
    poly = Polygon(ring)
    if not poly.is_valid or poly.area < 1e-9:
        raise ValueError("slab footprint collapses when projected to XY "
                         "(element is not horizontal)")
    return ring, thickness


def _footprint_from_tessellation(element, scale: float) -> tuple[list[tuple[float, float]], float]:
    settings = ifcopenshell.geom.settings()
    shape = cast(Any, ifcopenshell.geom.create_shape(settings, element))
    verts = np.asarray(shape.verts, dtype=np.float64).reshape(-1, 3) * scale
    faces = np.asarray(shape.faces, dtype=np.int64).reshape(-1, 3)
    tris = [Polygon(verts[[a, b, c]][:, :2]) for a, b, c in faces]
    merged = unary_union(tris)
    if merged.geom_type == "MultiPolygon":
        parts = list(getattr(merged, "geoms", []))
        merged = max(parts, key=lambda g: g.area) if parts else merged
    exterior = cast(Polygon, merged).exterior
    ring = [(float(x), float(y)) for x, y in exterior.coords]
    if len(ring) < 4:
        raise ValueError("tessellated mesh has no usable outer boundary")
    zmin, zmax = float(verts[:, 2].min()), float(verts[:, 2].max())
    return ring, zmax - zmin


def _slab_from_element(element, scale: float) -> Slab:
    shape_reps = list(element.Representation.Representations) \
        if element.Representation else []
    solids = [item for rep in shape_reps for item in rep.Items
              if item.is_a("IfcExtrudedAreaSolid")]
    errors: list[str] = []
    for solid in solids:
        try:
            ring, thickness = _footprint_from_extrusion(solid, scale)
            return Slab(points_m=ring, thickness_m=thickness,
                        cover_bottom_m=DEFAULT_COVER_M, cover_top_m=DEFAULT_COVER_M)
        except ValueError as exc:
            errors.append(str(exc))
    try:
        ring, thickness = _footprint_from_tessellation(element, scale)
        return Slab(points_m=ring, thickness_m=thickness,
                    cover_bottom_m=DEFAULT_COVER_M, cover_top_m=DEFAULT_COVER_M)
    except Exception as exc:  # noqa: BLE001 - the geom kernel raises varied
        # error types on odd representations; one bad slab must not kill
        # the whole import.
        errors.append(f"tessellation failed: {exc}")
    raise ValueError("; ".join(errors) or "no readable representation")


def import_slabs(path: str) -> list[tuple[str, Slab]]:
    """Return (display name, Slab) for every IfcSlab whose footprint is readable."""
    ifc_file = ifcopenshell.open(path)
    scale = _length_unit_scale_m(ifc_file)
    elements = ifc_file.by_type("IfcSlab")
    if not elements:
        raise ValueError(f"No IfcSlab elements found in {path}")
    results: list[tuple[str, Slab]] = []
    errors: list[str] = []
    for element in elements:
        name = element.Name or element.GlobalId
        try:
            results.append((name, _slab_from_element(element, scale)))
        except ValueError as exc:
            errors.append(f"{element.GlobalId} ({name}): {exc}")
    if not results:
        raise ValueError("Could not read any slab footprint. " + "; ".join(errors))
    return results
