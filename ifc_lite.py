"""IFC slab import without ifcopenshell (browser-safe: pure Python + shapely).

Handles the footprint path real models use — an IfcSlab whose representation
holds an IfcExtrudedAreaSolid with an IfcArbitraryClosedProfileDef (polyline /
composite curve) or IfcRectangleProfileDef, placed by the extrusion's Position
and the element's ObjectPlacement. The STEP text is read directly.

Anything else is refused with a message naming the element. The desktop app
keeps ifcopenshell (ifc_import.py) for the tessellation fallback.
"""
from __future__ import annotations

import math
import re

from shapely import Polygon

from model import Slab

DEFAULT_COVER_M = 0.025  # IFC carries no rebar cover; assume 25 mm both faces

_ENTITY_RE = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*?)\)\s*;", re.DOTALL)
_REF_RE = re.compile(r"#(\d+)")
_STR_RE = re.compile(r"'((?:[^']|'')*)'")
_NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")
_PREFIXES = {"MILLI": 1e-3, "CENTI": 1e-2, "DECI": 1e-1, "KILO": 1e3, "": 1.0}


class IfcLiteError(RuntimeError):
    """The built-in importer cannot read this model."""


# ------------------------------------------------------------------ STEP text

def _split_args(text: str) -> list[str]:
    """Split a STEP argument list on top-level commas (strings and nested
    parentheses respected)."""
    args: list[str] = []
    depth = 0
    in_str = False
    current: list[str] = []
    for i, ch in enumerate(text):
        if in_str:
            current.append(ch)
            if ch == "'":
                if text[i + 1:i + 2] == "'":
                    current.append("'")
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
            current.append(ch)
        elif ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        args.append("".join(current).strip())
    return args


def _entities(text: str) -> dict[int, tuple[str, list[str]]]:
    return {int(m.group(1)): (m.group(2), _split_args(m.group(3)))
            for m in _ENTITY_RE.finditer(text)}


def _ref(arg: str) -> int | None:
    match = _REF_RE.fullmatch(arg.strip())
    return int(match.group(1)) if match else None


def _string(arg: str) -> str:
    match = _STR_RE.search(arg)
    return match.group(1).replace("''", "'") if match else ""


def _numbers(arg: str) -> list[float]:
    return [float(v) for v in _NUM_RE.findall(arg)]


# ------------------------------------------------------------------ geometry

def _length_scale(ents: dict[int, tuple[str, list[str]]]) -> float:
    """Metres per project length unit (1.0 for METRE)."""
    for (name, args) in ents.values():
        if name == "IFCSIUNIT" and len(args) >= 4 \
                and args[1].strip(". ").upper() == "LENGTHUNIT":
            return _PREFIXES.get(args[0].strip(". ").upper(), 1.0)
    return 1.0


def _placement_args(ents: dict[int, tuple[str, list[str]]],
                    ref: int | None) -> tuple[list[float], list[float], list[float]]:
    """(location, axis, ref_direction) of an IfcAxis2Placement3D."""
    entity = ents.get(ref) if ref is not None else None
    location, axis, xdir = [0.0, 0.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]
    if entity is None or entity[0] not in ("IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D"):
        return location, axis, xdir
    for index, arg in enumerate(entity[1]):
        point_ref = _ref(arg)
        if point_ref is None:
            continue
        point = ents.get(point_ref)
        if point is None or point[0] != "IFCCARTESIANPOINT":
            continue
        coords = _numbers(point[1][0])
        if index == 0:
            location = (coords + [0.0, 0.0, 0.0])[:3]
        elif index == 1:
            axis = (coords + [0.0, 0.0, 1.0])[:3]
        elif index == 2:
            xdir = (coords + [1.0, 0.0, 0.0])[:3]
    return location, axis, xdir


def _matrix(ents: dict[int, tuple[str, list[str]]], ref: int | None) -> list[float]:
    """4x3 row-major placement matrix."""
    if ref is None:
        return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    location, axis, xdir = _placement_args(ents, ref)
    z = _unit(axis)
    dot = sum(a * b for a, b in zip(xdir, z, strict=True))
    x = _unit([xdir[i] - dot * z[i] for i in range(3)])
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return [x[0], y[0], z[0], location[0],
            x[1], y[1], z[1], location[1],
            x[2], y[2], z[2], location[2]]


def _unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm > 1e-12 else [1.0, 0.0, 0.0]


def _compose(outer: list[float], inner: list[float]) -> list[float]:
    """outer ∘ inner for two 4x3 row-major matrices."""
    result: list[float] = []
    for row in range(3):
        o = outer[row * 4: row * 4 + 4]
        result.extend([
            o[0] * inner[0] + o[1] * inner[4] + o[2] * inner[8],
            o[0] * inner[1] + o[1] * inner[5] + o[2] * inner[9],
            o[0] * inner[2] + o[1] * inner[6] + o[2] * inner[10],
            o[0] * inner[3] + o[1] * inner[7] + o[2] * inner[11] + o[3],
        ])
    return result


def _apply(matrix: list[float], x: float, y: float) -> tuple[float, float]:
    return (matrix[0] * x + matrix[1] * y + matrix[3],
            matrix[4] * x + matrix[5] * y + matrix[7])


def _curve_points(ents: dict[int, tuple[str, list[str]]], ref: int) -> list[tuple[float, float]]:
    entity = ents.get(ref)
    if entity is None:
        raise IfcLiteError("missing profile curve")
    name, args = entity
    if name == "IFCPOLYLINE":
        points: list[tuple[float, float]] = []
        for point_ref in (int(r) for r in _REF_RE.findall(args[0])):
            point = ents.get(point_ref)
            if point is None or point[0] != "IFCCARTESIANPOINT":
                continue
            coords = _numbers(point[1][0])
            points.append((coords[0], coords[1] if len(coords) > 1 else 0.0))
        return points
    if name == "IFCCOMPOSITECURVE":
        points = []
        for segment in (int(r) for r in _REF_RE.findall(args[0])):
            points.extend(_curve_points(ents, segment))
        return points
    raise IfcLiteError(f"unsupported closed profile curve {name}")


def _profile_points(ents: dict[int, tuple[str, list[str]]],
                    ref: int | None) -> list[tuple[float, float]]:
    entity = ents.get(ref) if ref is not None else None
    if entity is None:
        raise IfcLiteError("missing profile definition")
    name, args = entity
    if name == "IFCRECTANGLEPROFILEDEF" and len(args) >= 4:
        # (ProfileType, ProfileName, [Position,] XDim, YDim) — corner-anchored
        # at the Position origin, matching ifc_import._profile_points_xy.
        has_position = len(args) >= 5
        xdim = _numbers(args[3] if has_position else args[2])[0]
        ydim = _numbers(args[4] if has_position else args[3])[0]
        ox = oy = 0.0
        if has_position:
            location, _, _ = _placement_args(ents, _ref(args[2]))
            ox, oy = location[0], location[1]
        return [(ox, oy), (ox + xdim, oy), (ox + xdim, oy + ydim), (ox, oy + ydim)]
    if name == "IFCARBITRARYCLOSEDPROFILEDEF" and len(args) >= 3:
        curve = _ref(args[2])
        if curve is None:
            raise IfcLiteError("arbitrary profile without a curve")
        return _curve_points(ents, curve)
    raise IfcLiteError(f"unsupported profile {name}")


def _object_placement(ents: dict[int, tuple[str, list[str]]], ref: int | None) -> list[float]:
    """IfcLocalPlacement chain, outermost first."""
    matrix = _matrix(ents, None)
    chain: list[int] = []
    while ref is not None:
        placement = ents.get(ref)
        if placement is None or placement[0] != "IFCLOCALPLACEMENT":
            break
        chain.append(ref)
        parent = _ref(placement[1][0]) if placement[1] else None
        ref = parent
    for placement_ref in reversed(chain):
        relative = _ref(ents[placement_ref][1][3]) if len(ents[placement_ref][1]) > 3 else None
        matrix = _compose(matrix, _matrix(ents, relative))
    return matrix


def _representation_items(ents: dict[int, tuple[str, list[str]]],
                          shape_ref: int | None) -> list[int]:
    shape = ents.get(shape_ref) if shape_ref is not None else None
    if shape is None or shape[0] != "IFCPRODUCTDEFINITIONSHAPE":
        return []
    items: list[int] = []
    for rep_ref in (int(r) for r in _REF_RE.findall(shape[1][2] if len(shape[1]) > 2 else "")):
        rep = ents.get(rep_ref)
        if rep is not None and len(rep[1]) > 3:
            items.extend(int(r) for r in _REF_RE.findall(rep[1][3]))
    return items


def _slab_footprint(ents: dict[int, tuple[str, list[str]]],
                    element_ref: int) -> tuple[Polygon, float]:
    scale = _length_scale(ents)
    element = ents[element_ref]
    shape_ref = next((_ref(arg) for arg in element[1]
                      if _ref(arg) is not None
                      and ents.get(_ref(arg) or 0, ("", []))[0] == "IFCPRODUCTDEFINITIONSHAPE"),
                     None)
    outer = _object_placement(
        ents, _ref(element[1][0]) if element[1] else None)
    for item_ref in _representation_items(ents, shape_ref):
        item = ents.get(item_ref)
        if item is None or item[0] != "IFCEXTRUDEDAREASOLID":
            continue
        profile_ref = _ref(item[1][0])
        depth = _numbers(item[1][3])[0]
        points = _profile_points(ents, profile_ref)
        placement = _compose(outer, _matrix(ents, _ref(item[1][1])))
        world = [_apply(placement, x * scale, y * scale) for x, y in points]
        if len(set(world)) < 3:
            continue
        return Polygon(world).buffer(0), depth * scale
    raise IfcLiteError("no extruded area solid in the element's representations")


def import_slabs_lite(name: str, data: bytes) -> list[tuple[str, Slab]]:
    """Slabs in an IFC file as [(element name, Slab)], footprints in metres."""
    ents = _entities(data.decode("utf-8", errors="replace"))
    slabs: list[tuple[str, Slab]] = []
    for ref, (type_name, args) in sorted(ents.items()):
        if type_name not in ("IFCSLAB", "IFCSLABSTANDARDCASE", "IFCSLABELEMENTEDCASE"):
            continue
        label = _string(args[2]) if len(args) > 2 else f"#{ref}"
        try:
            footprint, thickness = _slab_footprint(ents, ref)
        except IfcLiteError as exc:
            raise IfcLiteError(f"{name}: slab {label!r}: {exc}") from exc
        points = [(round(x, 6), round(y, 6))
                  for x, y in list(footprint.exterior.coords)[:-1]]
        slabs.append((label, Slab(points_m=points, thickness_m=thickness,
                                  cover_bottom_m=DEFAULT_COVER_M,
                                  cover_top_m=DEFAULT_COVER_M)))
    if not slabs:
        raise IfcLiteError(f"{name}: no IfcSlab with an extruded area solid")
    return slabs
