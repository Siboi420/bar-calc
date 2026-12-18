"""Rebar length and weight calculation. Everything internal is SI (metres, kg).

Pipeline per mesh:
  1. Offset the slab polygon inward by the mesh cover (shapely buffer(-cover),
     mitred joins so rectangular slabs stay rectangular).
  2. Place centrelines across the offset polygon's extent perpendicular to the
     bar direction: either n = floor((L_inner - db)/spacing) + 1 with equal edge
     gaps, or (count mode) exactly n_bars rows with derived spacing span/n_bars.
  3. Clip each centreline against the offset polygon; EVERY resulting segment
     is one bar (never a bounding box, short stubs are kept — an L-shaped slab
     yields multiple distinct lengths per direction).
  4. plan length = clipped length + extension at both ends; hooks add a straight
     extension per end (factor × db, or an explicit hook_length_m override)
     and subtract bend deductions; an optional second bend repeats that at the
     end of the hook leg; laps add lap_coefficient * db per lap.
  5. weight = cutting_length * unit_mass (unrounded); schedule rounds cutting
     lengths UP to 10 mm for fabrication but weights keep unrounded values.
  6. Slope wrap: on a sloped slab (slope_run_m set) every top-layer bar
     continues past the reduced top face DOWN the sloped face to the bottom
     of the slope (base outline); the two leg lengths count in plan and
     cutting length and the 3D polyline bends down the slope. The top mesh
     also grows contour bars ON the sloped face (parallel to the base edge,
     one row per mesh position), so the slope carries a full bar grid.

Each instance also carries a 3D drawing polyline (extensions and hook legs
included) used by the 3D viewer; extensions/hooks do not change lengths,
the slope wrap of step 6 does.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import replace
from typing import cast

from shapely import Geometry
from shapely.geometry import GeometryCollection, LineString, MultiLineString, Polygon
from shapely.geometry import Point as GeoPoint
from shapely.geometry.polygon import orient

from model import BarInstance, CalculationResult, Mesh, MeshSubtotal, ScheduleRow, Slab
from units import mm_to_m

# --- Hook geometry factors (multiples of bar diameter db) -------------------
# Straight hook extensions, ACI 318R / SNI 2847 style simplification.
HOOK_EXTENSION_FACTOR_DB: dict[int, float] = {90: 12.0, 135: 6.0, 180: 4.0}
# Minimum straight extension of a 180-degree (seismic) hook, SNI 2847 / ACI 318.
HOOK_MIN_EXTENSION_M = 0.065  # >= 65 mm
# Bend deductions applied per hooked end, ACI 318R-style bend allowance.
BEND_DEDUCTION_FACTOR_DB: dict[int, float] = {90: 2.0, 135: 2.0, 180: 1.5}
# Default lap allowance: ~40 * db per lap (editable via lap_coefficient_db).
DEFAULT_LAP_COEFFICIENT_DB = 40.0

_EPS_LENGTH_M = 1e-9  # below this a "segment" is a degenerate point, not a bar

Point = tuple[float, float]


def _mesh_cover_m(slab: Slab, mesh: Mesh) -> float:
    """Mesh cover override wins; otherwise the slab cover of that face."""
    if mesh.cover_m is not None and mesh.cover_m > 0.0:
        return mesh.cover_m
    if mesh.layer_side == "bottom":
        return slab.cover_bottom_m
    return slab.cover_top_m


def inset_polygon(points_m: list[Point], run_m: float) -> list[Point]:
    """Mitre-inset a simple polygon by run_m: every vertex moves to the
    intersection of the inward-offset lines of its two adjacent edges, so
    vertex count and order are preserved and edges stay paired 1:1 (a sloped
    footing face runs from base vertex i to top vertex i).
    """
    ring = list(orient(Polygon(points_m), sign=1.0).exterior.coords)[:-1]  # CCW
    n = len(ring)
    normals: list[tuple[float, float]] = []
    for i in range(n):
        (x0, y0), (x1, y1) = ring[i], ring[(i + 1) % n]
        length = math.hypot(x1 - x0, y1 - y0)
        normals.append((-(y1 - y0) / length, (x1 - x0) / length))  # inward (CCW)
    out: list[Point] = []
    for i in range(n):
        # vertex i = intersection of the offset lines of edges (i-1) and (i)
        (ax, ay) = ring[i - 1]
        (bx, by) = ring[i]
        (cx, cy) = ring[(i + 1) % n]
        a = (ax + run_m * normals[i - 1][0], ay + run_m * normals[i - 1][1])
        d1 = (bx - ax, by - ay)  # direction of edge (i-1): ring[i-1] -> ring[i]
        b = (bx + run_m * normals[i][0], by + run_m * normals[i][1])
        d2 = (cx - bx, cy - by)
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(cross) < 1e-12:
            # collinear adjacent edges: the offset lines never meet; push the
            # vertex along the averaged normal instead
            nx = normals[i - 1][0] + normals[i][0]
            ny = normals[i - 1][1] + normals[i][1]
            norm = math.hypot(nx, ny) or 1.0
            out.append((ring[i][0] + run_m * nx / norm, ring[i][1] + run_m * ny / norm))
            continue
        t = ((b[0] - a[0]) * d2[1] - (b[1] - a[1]) * d2[0]) / cross
        out.append((a[0] + t * d1[0], a[1] + t * d1[1]))
    poly = Polygon(out)
    orig = Polygon(points_m)
    if not poly.is_valid or poly.area <= 0.0 or not poly.within(orig):
        raise ValueError(
            "Slope run is too large for this outline "
            "(the sloped top face collapses or self-intersects)")
    return out


def _offset_polygon(slab: Slab, mesh: Mesh) -> Polygon:
    """Slab polygon buffered inward by the mesh cover. Mitred joins keep
    rectangular inner regions sharp instead of rounding corners.
    On a sloped slab the top layers sit on the reduced top face: their
    outline is the base outline mitre-inset by the slope run first."""
    points = slab.points_m
    if slab.slope_run_m and mesh.layer_side == "top":
        points = inset_polygon(points, slab.slope_run_m)
    poly = Polygon(points)
    if not poly.is_valid:
        raise ValueError("Slab polygon is self-intersecting or invalid")
    offset = poly.buffer(-_mesh_cover_m(slab, mesh), join_style="mitre")
    if offset.is_empty:
        raise ValueError(
            f"Offset with cover {_mesh_cover_m(slab, mesh):.3f} m consumes the whole slab; "
            "reduce cover or check polygon size")
    return offset


def _contour_leg_m(near: Point, far: Point, base_boundary: LineString,
                   z_end_m: float, reach_m: float) -> tuple[float, float, float]:
    """One contour-bar leg: from its endpoint `near` continue straight on in
    plan (away from `far`) until the base outline, descending the adjacent
    sloped face to the bottom of the slope."""
    dx, dy = near[0] - far[0], near[1] - far[1]
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    ray = LineString([near, (near[0] + ux * reach_m, near[1] + uy * reach_m)])
    hit = ray.intersection(base_boundary)
    points: list[Point] = []
    if hit is not None and not hit.is_empty:
        points = [(g.coords[0][0], g.coords[0][1])
                  for g in getattr(hit, "geoms", [hit]) if g.geom_type == "Point"]
    if not points:  # pathological: the ray never crosses the base outline
        return (near[0], near[1], z_end_m)
    nearest = min(points, key=lambda p: math.dist(p, near))
    return (nearest[0], nearest[1], z_end_m)


def _contour_rows_m(slab: Slab, mesh: Mesh,
                    face_len_m: float) -> list[tuple[float, float]]:
    """(distance along the sloped face from the top-face edge, horizontal
    cover offset) of each contour row.

    The band that can hold a row at cover runs from `slope_start` (or one
    cover above the bottom face, whichever is higher — where the sloped face
    starts) up to `thickness - cover` (cover to the top face); rows start at
    the bottom of the band and step up-slope by the mesh spacing, so the
    slope grid reaches the edge instead of stopping a spacing short. A band
    thinner than two covers (slope_start close to the thickness) cannot hold
    a full-cover layer, so its cover is reduced to half the band: the slope
    keeps its bars instead of losing them all.
    """
    delta_t = slab.thickness_m - (slab.slope_start_m or 0.0)
    cover_m = min(_mesh_cover_m(slab, mesh), delta_t / 2.0)
    db_m = mm_to_m(mesh.bar_type.diameter_mm)
    offset = _offset_polygon(slab, mesh)
    ominx, ominy, omaxx, omaxy = offset.bounds
    lo, hi = (ominx, omaxx) if mesh.direction == "Y" else (ominy, omaxy)
    positions = _bar_positions(lo, hi, db_m, mesh.spacing_m, mesh.n_bars)
    if not positions:
        return []
    if len(positions) > 1:
        spacing_m = positions[1] - positions[0]
    elif mesh.n_bars:
        spacing_m = (hi - lo) / mesh.n_bars
    else:
        spacing_m = mesh.spacing_m
    if spacing_m <= 0.0:
        return []
    z_lo = max(slab.slope_start_m or 0.0, cover_m)
    z_hi = slab.thickness_m - cover_m
    rise_m = spacing_m * delta_t / face_len_m  # spacing along the face -> z
    cover_h_m = cover_m * face_len_m / delta_t
    rows: list[tuple[float, float]] = []
    for k in itertools.count(0):
        z_m = z_lo + k * rise_m
        if z_m > z_hi + 1e-9:
            break
        rows.append(((slab.thickness_m - z_m) * face_len_m / delta_t,
                     cover_h_m))
    return sorted(rows)


def _slope_contour_bars(slab: Slab, mesh: Mesh, mesh_index: int,
                        lap_coefficient_db: float = DEFAULT_LAP_COEFFICIENT_DB,
                        ) -> list[BarInstance]:
    """Contour bars on the sloped face, parallel to the mesh bars.

    A Y mesh gets Y-running contour bars on the x=min/x=max slope faces; an X
    mesh gets X-running ones on the y=min/y=max faces. Rows start at the
    bottom of the cover band and step up the face at the mesh spacing (see
    `_contour_rows_m`), so the slope grid reaches the base edge with
    cover. Row s sits at
    z = thickness - s*delta_t and its cross-section is
    inset_polygon(base, run*(1-s) + cover*L/delta_t), so the perpendicular
    cover to the inclined face equals the mesh cover exactly. The bar of a
    row is the extreme boundary edge on that cross-section, extended at both
    ends along its own line to the base outline (legs down the adjacent
    sloped faces, like the wrap legs, so the bar spans the full depth).
    Extension, hooks and the second bend attach at the leg ends exactly as
    on a wrapped flat bar (`_bar_polyline_m` / `_cutting_length_m`), so a
    bent mesh bends its slope bars too.
    """
    z_end_m = slab.slope_start_m or 0.0
    base_boundary = cast(LineString, Polygon(slab.points_m).boundary)
    bminx, bminy, bmaxx, bmaxy = base_boundary.bounds
    reach_m = math.hypot(bmaxx - bminx, bmaxy - bminy) * 2.0 + 1.0
    run_m = cast(float, slab.slope_run_m)
    delta_t = slab.thickness_m - (slab.slope_start_m or 0.0)
    face_len_m = math.hypot(run_m, delta_t)
    db_m = mm_to_m(mesh.bar_type.diameter_mm)

    tol_m = 1e-9  # cut just inside the extreme edge so the chord is the full edge
    instances: list[BarInstance] = []
    for dist_m, cover_h_m in _contour_rows_m(slab, mesh, face_len_m):
        s = dist_m / face_len_m
        # Rows sit on the sloped band, plan inset 0 (base edge) .. run (top-face
        # edge); a row whose cover offset pushes it past the run has no room on
        # this face and is simply dropped (never clamped onto the edge line).
        inset_m = run_m * (1.0 - s) + cover_h_m
        if inset_m > run_m + 1e-9:
            continue
        try:
            ring = inset_polygon(slab.points_m, inset_m)
        except ValueError:
            continue  # this row's cross-section collapses on this outline
        poly = Polygon(ring)
        minx, miny, maxx, maxy = poly.bounds
        if mesh.direction == "Y":
            cuts = [((minx + tol_m, miny - 1.0), (minx + tol_m, maxy + 1.0)),
                    ((maxx - tol_m, miny - 1.0), (maxx - tol_m, maxy + 1.0))]
        else:
            cuts = [((minx - 1.0, miny + tol_m), (maxx + 1.0, miny + tol_m)),
                    ((minx - 1.0, maxy - tol_m), (maxx + 1.0, maxy - tol_m))]
        for cut in cuts:
            hit = poly.intersection(LineString(cut))
            for part in _iter_line_strings(hit):
                coords = list(part.coords)
                (x0, y0), (x1, y1) = coords[0], coords[-1]
                chord_m = math.hypot(x1 - x0, y1 - y0)
                if chord_m < _EPS_LENGTH_M:
                    continue  # degenerate contact, not a bar
                z_m = slab.thickness_m - s * delta_t
                leg_a = _contour_leg_m((x0, y0), (x1, y1), base_boundary,
                                       z_end_m, reach_m)
                leg_b = _contour_leg_m((x1, y1), (x0, y0), base_boundary,
                                       z_end_m, reach_m)
                legs_m = (math.dist((x0, y0, z_m), leg_a)
                          + math.dist((x1, y1, z_m), leg_b))
                cut_len_m = _cutting_length_m(chord_m, mesh, db_m,
                                              lap_coefficient_db) + legs_m
                instances.append(BarInstance(
                    mark="",  # filled after schedule grouping
                    mesh_index=mesh_index,
                    direction=mesh.direction,
                    bar_type=mesh.bar_type,
                    centreline_m=((x0, y0), (x1, y1)),
                    polyline_m=_bar_polyline_m((x0, y0), (x1, y1), z_m, mesh,
                                               db_m, leg_a, leg_b),
                    z_m=z_m,
                    plan_length_m=(chord_m + 2.0 * mesh.extend_into_support_m
                                   + legs_m),
                    cutting_length_m=cut_len_m,
                    weight_kg=cut_len_m * mesh.bar_type.unit_mass,
                ))
    return instances


def _bar_positions(axis_min_m: float, axis_max_m: float, db_m: float,
                   spacing_m: float, n_bars: int | None = None) -> list[float]:
    """Centre positions of mesh rows across one axis of the offset polygon.

    Spacing mode: n = floor((L_inner - db)/spacing) + 1; rows are centred so
    the gap from the boundary to the first/last bar face is equal on both sides.
    Count mode (n_bars given, wins over spacing_m): exactly n_bars rows, derived
    spacing span/n_bars, also centred (edge gap = spacing/2).
    """
    span_m = axis_max_m - axis_min_m
    if n_bars is not None:
        spacing_m = span_m / n_bars
        n = n_bars
    else:
        n = math.floor((span_m - db_m) / spacing_m) + 1
        if n <= 0:
            return []
    edge_gap_m = (span_m - (n - 1) * spacing_m) / 2.0
    return [axis_min_m + edge_gap_m + i * spacing_m for i in range(n)]


def _iter_line_strings(geom: Geometry) -> list[LineString]:
    """Flatten any intersection result into its contiguous LineString parts."""
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, (MultiLineString, GeometryCollection)):
        parts: list[LineString] = []
        for part in geom.geoms:
            parts.extend(_iter_line_strings(part))
        return parts
    return []


def _clip_segments(poly: Polygon, start_m: Point, end_m: Point) -> list[tuple[Point, Point]]:
    """Intersect a centreline with the offset polygon; return every segment."""
    geom = poly.intersection(LineString([start_m, end_m]))
    if geom is None or geom.is_empty:
        return []
    segments: list[tuple[Point, Point]] = []
    for part in _iter_line_strings(geom):
        coords: list[Point] = [(float(x), float(y)) for x, y in part.coords]
        for a, b in itertools.pairwise(coords):
            segments.append((a, b))
    return segments


def _outward_normal_at(poly: Polygon, point: Point, tol: float = 1e-7) -> Point:
    """Outward unit normal of the boundary of poly at point (on that boundary).

    A point sitting exactly on a vertex matches two edges; their normals are
    averaged (the same trick inset_polygon uses for mitre corners).
    """
    geoms = list(getattr(poly, "geoms", [poly]))
    hits: list[Point] = []
    for geom in geoms:
        if not isinstance(geom, Polygon):
            continue
        ring = list(orient(geom, sign=1.0).exterior.coords)[:-1]  # CCW, deduped
        for i, (x0, y0) in enumerate(ring):
            x1, y1 = ring[(i + 1) % len(ring)]
            ex, ey = x1 - x0, y1 - y0
            length = math.hypot(ex, ey)
            if length == 0.0:
                continue
            # Perpendicular distance and projection along the edge's line.
            d = ((point[0] - x0) * ey - (point[1] - y0) * ex) / length
            t = ((point[0] - x0) * ex + (point[1] - y0) * ey) / length
            if abs(d) < tol and -tol <= t <= length + tol:
                hits.append((ey / length, -ex / length))  # outward for a CCW ring
    if not hits:
        raise ValueError("slope wrap: centreline endpoint is not on the offset boundary")
    if len(hits) > 1:  # vertex: average the adjacent edge normals
        nx, ny = sum(h[0] for h in hits), sum(h[1] for h in hits)
        norm = math.hypot(nx, ny)
        return (nx / norm, ny / norm)
    return hits[0]


def _wrap_leg_endpoint_m(offset: Polygon, base_boundary: LineString,
                         seg_endpoint: Point, z_end_m: float,
                         reach_m: float) -> tuple[float, float, float]:
    """One slope-wrap leg end for a top-mesh bar.

    Cast a ray from the centreline endpoint along the outward normal of the
    offset-polygon boundary edge and stop it at the base outline: the leg
    runs down the sloped face to the bottom of the slope. Returns the 3D
    point (xy on the base outline, z at the bottom of the sloped face).
    """
    n_x, n_y = _outward_normal_at(offset, seg_endpoint)
    ray = LineString([seg_endpoint,
                      (seg_endpoint[0] + n_x * reach_m,
                       seg_endpoint[1] + n_y * reach_m)])
    hit = ray.intersection(base_boundary)
    points: list[Point] = []
    if hit is not None and not hit.is_empty:
        points = [(g.coords[0][0], g.coords[0][1])
                  for g in getattr(hit, "geoms", [hit]) if g.geom_type == "Point"]
    if not points:  # pathological: the ray never crosses the base outline
        near = base_boundary.interpolate(base_boundary.project(GeoPoint(seg_endpoint)))
        return (near.coords[0][0], near.coords[0][1], z_end_m)
    nearest = min(points, key=lambda p: math.dist(p, seg_endpoint))
    return (nearest[0], nearest[1], z_end_m)


def _extend_along_leg_m(end_3d: tuple[float, float, float],
                        neighbour_3d: tuple[float, float, float],
                        ext_m: float) -> tuple[tuple[float, float, float], Point]:
    """Extension end past a slope-wrap leg end, collinear with the leg.

    Returns the 3D end point and the planar unit outward direction: hooks
    bend from the leg end, so the "outward" direction is the leg direction.
    """
    dx = end_3d[0] - neighbour_3d[0]
    dy = end_3d[1] - neighbour_3d[1]
    dz = end_3d[2] - neighbour_3d[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    u = (dx / length, dy / length, dz / length)
    planar = math.hypot(u[0], u[1]) or 1.0
    return ((end_3d[0] + u[0] * ext_m, end_3d[1] + u[1] * ext_m,
             end_3d[2] + u[2] * ext_m),
            (u[0] / planar, u[1] / planar))


def _bend_extension_m(angle_deg: int, length_m: float | None, db_m: float) -> float:
    """Effective straight leg length for one bend.

    An explicit length wins outright (no 65 mm floor); otherwise factor × db,
    with 180° hooks floored at 65 mm (SNI/ACI seismic hook).
    """
    if length_m is not None:
        return length_m
    extension = HOOK_EXTENSION_FACTOR_DB[angle_deg] * db_m
    return max(extension, HOOK_MIN_EXTENSION_M) if angle_deg == 180 else extension


def _hook_endpoint_m(ex: float, ey: float, out_x: float, out_y: float,
                     z_m: float, angle_deg: int, leg_m: float, db_m: float,
                     s_z: float) -> tuple[float, float, float]:
    """End point of a hook leg bent at angle_deg from the bar end (ex, ey).

    The leg direction is cos(θ)·outward + sin(θ)·ŝ, ŝ being the into-slab
    direction at that end (see `_bar_polyline_m`). 180° return legs are offset
    by 1 db along ŝ so they stay visible next to the bar axis.
    """
    if angle_deg == 180:
        z_m += s_z * db_m
    angle = math.radians(angle_deg)
    return (ex + leg_m * math.cos(angle) * out_x,
            ey + leg_m * math.cos(angle) * out_y,
            z_m + leg_m * math.sin(angle) * s_z)


def _bar_polyline_m(seg_start: Point, seg_end: Point, z_m: float,
                    mesh: Mesh, db_m: float,
                    wrap_a: tuple[float, float, float] | None = None,
                    wrap_b: tuple[float, float, float] | None = None) -> tuple[tuple[float, float, float], ...]:
    """3D drawing polyline for one bar: [second bend] -> hook leg -> extension
    end A -> extension end B -> hook leg -> [second bend]. The second bend
    starts at the end of the hook leg, using the same direction convention.
    Extension/hook points are omitted when those inputs are 0/None; cutting and
    plan lengths are unaffected.

    Slope wrap (wrap_a/wrap_b given): the physical bar ends are the leg ends
    down the sloped face, so the path is extension end A -> centreline A ->
    centreline B -> extension end B (the collinear extension point merges
    into the straight run) and hooks/bends attach at the leg ends.
    """
    dx, dy = seg_end[0] - seg_start[0], seg_end[1] - seg_start[1]
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    # Into-slab direction: away from a flat face (+z for bottom, -z for top),
    # but a slope-attached end sits on the inclined face, whose inward normal
    # points UP — so its hooks bend up into the concrete, not below the base.
    s_z = 1.0 if mesh.layer_side == "bottom" or wrap_a is not None else -1.0
    ext = mesh.extend_into_support_m
    if wrap_a is None or wrap_b is None:
        a = (seg_start[0] - ux * ext, seg_start[1] - uy * ext, z_m)
        b = (seg_end[0] + ux * ext, seg_end[1] + uy * ext, z_m)
        out_a, out_b = (-ux, -uy), (ux, uy)
        path = (a, b)
    else:
        a, out_a = _extend_along_leg_m(wrap_a, (seg_start[0], seg_start[1], z_m), ext)
        b, out_b = _extend_along_leg_m(wrap_b, (seg_end[0], seg_end[1], z_m), ext)
        path = (a, (seg_start[0], seg_start[1], z_m),
                (seg_end[0], seg_end[1], z_m), b)
    if mesh.hook_angle_deg is None:
        return path
    leg_m = _bend_extension_m(mesh.hook_angle_deg, mesh.hook_length_m, db_m)
    hook_a = _hook_endpoint_m(a[0], a[1], out_a[0], out_a[1], a[2],
                              mesh.hook_angle_deg, leg_m, db_m, s_z)
    hook_b = _hook_endpoint_m(b[0], b[1], out_b[0], out_b[1], b[2],
                              mesh.hook_angle_deg, leg_m, db_m, s_z)
    if mesh.bend2_angle_deg is not None:
        leg2 = _bend_extension_m(mesh.bend2_angle_deg, mesh.bend2_length_m, db_m)
        bend2_a = _hook_endpoint_m(hook_a[0], hook_a[1], out_a[0], out_a[1], hook_a[2],
                                   mesh.bend2_angle_deg, leg2, db_m, s_z)
        bend2_b = _hook_endpoint_m(hook_b[0], hook_b[1], out_b[0], out_b[1], hook_b[2],
                                   mesh.bend2_angle_deg, leg2, db_m, s_z)
        return (bend2_a, hook_a, *path, hook_b, bend2_b)
    return (hook_a, *path, hook_b)


def _cutting_length_m(clipped_len_m: float, mesh: Mesh, db_m: float, lap_coefficient_db: float) -> float:
    length = clipped_len_m + 2.0 * mesh.extend_into_support_m
    if mesh.hook_angle_deg is not None:
        extension = _bend_extension_m(mesh.hook_angle_deg, mesh.hook_length_m, db_m)
        deduction = BEND_DEDUCTION_FACTOR_DB[mesh.hook_angle_deg] * db_m
        length += 2.0 * (extension - deduction)  # hooks at both ends of the bar
        if mesh.bend2_angle_deg is not None:
            # Second bend starts at the end of the hook leg; same formula.
            ext2 = _bend_extension_m(mesh.bend2_angle_deg, mesh.bend2_length_m, db_m)
            ded2 = BEND_DEDUCTION_FACTOR_DB[mesh.bend2_angle_deg] * db_m
            length += 2.0 * (ext2 - ded2)
    length += mesh.lap * lap_coefficient_db * db_m
    return length


def _round_up_to_10mm(length_m: float) -> float:
    """Fabrication rounding: round cutting length UP to the next 10 mm."""
    mm = round(length_m * 1000.0, 6)  # kill float noise at micron level
    return math.ceil(mm / 10.0 - 1e-9) * 10.0 / 1000.0


def _top_layer_offset(meshes: list[Mesh]) -> int:
    """First top-face layer index under the shared numbering: the top
    layers continue after the bottom ones, so a layer index is unique
    across the whole slab."""
    bottom = [m.layer_index for m in meshes if m.layer_side == "bottom"]
    return max(bottom) + 1 if bottom else 0


def _bar_z_m(slab: Slab, mesh: Mesh, db_m: float, top_offset: int) -> float:
    """Centreline height above slab bottom for this mesh's layer.

    Layer numbering is shared across faces: bottom layers count UP from
    the bottom cover (layer 0 = bottom cover layer); top layers continue
    after them and count DOWN from the top cover — the first top layer
    (`top_offset`) sits on the top cover.
    """
    if mesh.layer_side == "bottom":
        return slab.cover_bottom_m + db_m / 2.0 + mesh.layer_index * db_m
    return (slab.thickness_m - slab.cover_top_m - db_m / 2.0
            - (mesh.layer_index - top_offset) * db_m)


def calculate_bars(slab: Slab, meshes: list[Mesh], lap_coefficient_db: float = DEFAULT_LAP_COEFFICIENT_DB) -> CalculationResult:
    """Run the full take-off for a slab and its mesh list."""
    slab_area_m2 = Polygon(slab.points_m).area

    instances: list[BarInstance] = []
    subtotals: list[MeshSubtotal] = []
    top_layer_offset = _top_layer_offset(meshes)

    # Slope wrap: on a sloped slab every top-layer bar continues past the
    # reduced top face down the sloped face to the bottom of the slope.
    wrap_z_m = slab.slope_start_m or 0.0  # bottom of the sloped face
    base_boundary: LineString | None = None
    wrap_reach_m = 0.0
    if slab.slope_run_m:
        base_boundary = cast(LineString, Polygon(slab.points_m).boundary)
        bminx, bminy, bmaxx, bmaxy = base_boundary.bounds
        wrap_reach_m = math.hypot(bmaxx - bminx, bmaxy - bminy) * 2.0 + 1.0

    for mesh_index, mesh in enumerate(meshes):
        offset = _offset_polygon(slab, mesh)
        db_m = mm_to_m(mesh.bar_type.diameter_mm)
        minx, miny, maxx, maxy = offset.bounds
        if mesh.direction == "X":
            # Horizontal bars: rows spaced across the Y extent of the offset region.
            positions = _bar_positions(miny, maxy, db_m, mesh.spacing_m, mesh.n_bars)
            centrelines = [((minx, y), (maxx, y)) for y in positions]
        else:
            # Vertical bars: columns spaced across the X extent.
            positions = _bar_positions(minx, maxx, db_m, mesh.spacing_m, mesh.n_bars)
            centrelines = [((x, miny), (x, maxy)) for x in positions]
        span_m = (maxy - miny) if mesh.direction == "X" else (maxx - minx)
        effective_spacing_m = span_m / mesh.n_bars if mesh.n_bars else mesh.spacing_m

        z_m = _bar_z_m(slab, mesh, db_m, top_layer_offset)
        mesh_length_m = 0.0
        mesh_weight_kg = 0.0
        mesh_bar_count = 0

        for start, end in centrelines:
            for seg_start, seg_end in _clip_segments(offset, start, end):
                clipped_len_m = math.dist(seg_start, seg_end)
                if clipped_len_m < _EPS_LENGTH_M:
                    continue  # degenerate point contact, not a bar
                wrap_a = wrap_b = None
                leg_len_m = 0.0
                if mesh.layer_side == "top" and base_boundary is not None:
                    wrap_a = _wrap_leg_endpoint_m(offset, base_boundary, seg_start,
                                                  wrap_z_m, wrap_reach_m)
                    wrap_b = _wrap_leg_endpoint_m(offset, base_boundary, seg_end,
                                                  wrap_z_m, wrap_reach_m)
                    leg_len_m = (math.dist((seg_start[0], seg_start[1], z_m), wrap_a)
                                 + math.dist((seg_end[0], seg_end[1], z_m), wrap_b))
                plan_len_m = clipped_len_m + 2.0 * mesh.extend_into_support_m + leg_len_m
                cut_len_m = (_cutting_length_m(clipped_len_m, mesh, db_m,
                                               lap_coefficient_db) + leg_len_m)
                weight_kg = cut_len_m * mesh.bar_type.unit_mass
                instances.append(BarInstance(
                    mark="",  # filled after schedule grouping
                    mesh_index=mesh_index,
                    direction=mesh.direction,
                    bar_type=mesh.bar_type,
                    centreline_m=(seg_start, seg_end),
                    polyline_m=_bar_polyline_m(seg_start, seg_end, z_m, mesh, db_m,
                                               wrap_a, wrap_b),
                    z_m=z_m,
                    plan_length_m=plan_len_m,
                    cutting_length_m=cut_len_m,
                    weight_kg=weight_kg,
                ))
                mesh_length_m += cut_len_m
                mesh_weight_kg += weight_kg
                mesh_bar_count += 1

        # Contour bars on the sloped face: down-slope legs + contour rows
        # give the slope a full bar grid (top meshes only).
        if slab.slope_run_m and mesh.layer_side == "top":
            for inst in _slope_contour_bars(slab, mesh, mesh_index,
                                            lap_coefficient_db):
                instances.append(inst)
                mesh_length_m += inst.cutting_length_m
                mesh_weight_kg += inst.weight_kg
                mesh_bar_count += 1

        subtotals.append(MeshSubtotal(mesh_index, mesh_bar_count, mesh_length_m,
                                      mesh_weight_kg, effective_spacing_m))

    # --- Schedule: group identical bars (type + cutting length rounded up to 10 mm)
    groups: dict[tuple[str, float], list[BarInstance]] = {}
    order: list[tuple[str, float]] = []
    for inst in instances:
        key = (inst.bar_type.name, _round_up_to_10mm(inst.cutting_length_m))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(inst)

    rows: list[ScheduleRow] = []
    marked_instances: list[BarInstance] = []
    for i, key in enumerate(order):
        members = groups[key]
        mark = f"B{i + 1}"
        cut_mm = key[1] * 1000.0
        rows.append(ScheduleRow(
            mark=mark,
            bar_type_name=key[0],
            diameter_mm=members[0].bar_type.diameter_mm,
            cutting_length_m=cut_mm / 1000.0,
            quantity=len(members),
            total_length_m=sum(m.cutting_length_m for m in members),
            total_weight_kg=sum(m.weight_kg for m in members),
        ))
        for m in members:
            marked_instances.append(replace(m, mark=mark))

    grand_len = sum(r.total_length_m for r in rows)
    grand_wt = sum(r.total_weight_kg for r in rows)
    ratio = grand_wt / slab_area_m2 if slab_area_m2 > 0 else 0.0

    return CalculationResult(
        instances=marked_instances,
        subtotals=subtotals,
        rows=rows,
        grand_total_length_m=grand_len,
        grand_total_weight_kg=grand_wt,
        slab_area_m2=slab_area_m2,
        reinforcement_ratio_kg_per_m2=ratio,
    )
