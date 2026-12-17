"""Domain models for the RC rebar take-off tool.

All geometric dimensions are stored in SI (metres) except bar diameter, which
is catalogued in millimetres because rebar sizes and their unit masses are
defined that way (6/8/10/13/... mm). Conversion happens only via units.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from units import mm_to_m

STEEL_DENSITY_KG_PER_M3 = 7850.0


@dataclass(frozen=True)
class BarType:
    """A rebar size from the library. `unit_mass_kg_per_m` may be overridden
    (e.g. imported steel with certified mass); None means compute it from
    diameter and steel density."""

    name: str
    diameter_mm: float
    unit_mass_kg_per_m: float | None = None
    colour: str = "#1f77b4"  # hex colour used by UI and 3D view

    @property
    def unit_mass(self) -> float:
        """kg per metre of bar."""
        if self.unit_mass_kg_per_m is not None:
            return self.unit_mass_kg_per_m
        d_m = mm_to_m(self.diameter_mm)
        return (math.pi / 4.0) * d_m * d_m * STEEL_DENSITY_KG_PER_M3


def default_bar_library() -> list[BarType]:
    """Built-in diameter library (SI naming convention in mm)."""
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
               "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
    sizes = [6, 8, 10, 13, 16, 19, 22, 25, 29, 32]
    return [BarType(name=f"D{d}", diameter_mm=float(d), colour=palette[i])
            for i, d in enumerate(sizes)]


@dataclass
class Mesh:
    """One mesh layer: bars of one direction and size, placed on one face
    of the slab. Layer numbering is shared across faces: bottom layers
    count up from the bottom cover; top layers continue after them and
    count down from the top cover."""

    direction: str                      # "X" = horizontal bars, "Y" = vertical
    bar_type: BarType
    spacing_m: float                    # centre-to-centre spacing (SI); ignored when n_bars is set
    n_bars: int | None = None           # row/column count; wins over spacing_m when set
    cover_m: float | None = None        # override slab cover for this mesh
    layer_side: str = "bottom"          # "bottom" or "top"
    layer_index: int = 0                # shared numbering (bottom: 0 = bottom cover layer)
    hook_angle_deg: int | None = None   # 90 / 135 / 180, None = no hooks
    hook_length_m: float | None = None  # per-end hook leg override (SI); wins over the angle formula
    bend2_angle_deg: int | None = None  # second bend at the end of the hook leg (requires a hook)
    bend2_length_m: float | None = None # its leg length override (SI); None = angle formula
    extend_into_support_m: float = 0.0  # straight extension at each end
    lap: int = 0                        # number of extra laps per bar
    colour: str | None = None           # UI/3D colour; None = inherit bar type colour

    def __post_init__(self) -> None:
        if self.direction not in ("X", "Y"):
            raise ValueError(f"Mesh.direction must be 'X' or 'Y', got {self.direction!r}")
        if self.layer_side not in ("bottom", "top"):
            raise ValueError(f"Mesh.layer_side must be 'bottom' or 'top', got {self.layer_side!r}")
        if self.hook_angle_deg is not None and self.hook_angle_deg not in (90, 135, 180):
            raise ValueError(f"hook_angle_deg must be 90/135/180 or None, got {self.hook_angle_deg!r}")
        if self.n_bars is not None and self.n_bars < 1:
            raise ValueError(f"n_bars must be >= 1 or None, got {self.n_bars!r}")
        if self.hook_length_m is not None and self.hook_length_m <= 0.0:
            raise ValueError(f"hook_length_m must be positive or None, got {self.hook_length_m!r}")
        if self.bend2_angle_deg is not None:
            if self.bend2_angle_deg not in (90, 135, 180):
                raise ValueError(
                    f"bend2_angle_deg must be 90/135/180 or None, got {self.bend2_angle_deg!r}")
            if self.hook_angle_deg is None:
                raise ValueError("bend2_angle_deg requires hook_angle_deg")
        if self.bend2_length_m is not None and self.bend2_length_m <= 0.0:
            raise ValueError(f"bend2_length_m must be positive or None, got {self.bend2_length_m!r}")


@dataclass
class Slab:
    """Closed simple polygon in plan (metres), any shape — rectangle, L-shape,
    etc. `slope_run_m` turns it into a sloped footing: the top face is the
    base outline mitre-inset by that run (None = flat slab). `slope_start_m`
    keeps the walls vertical from the bottom up to that height and tapers
    only above it (None or 0 = taper from the bottom face)."""

    points_m: list[tuple[float, float]]
    thickness_m: float
    cover_bottom_m: float
    cover_top_m: float
    slope_run_m: float | None = None  # None = flat slab (constant thickness)
    slope_start_m: float | None = None  # height of the straight bottom band

    def __post_init__(self) -> None:
        if len(self.points_m) < 3:
            raise ValueError("Slab needs at least 3 polygon points")
        for name, value in (("thickness_m", self.thickness_m),
                            ("cover_bottom_m", self.cover_bottom_m),
                            ("cover_top_m", self.cover_top_m)):
            if value <= 0.0:
                raise ValueError(f"Slab.{name} must be positive, got {value}")
        if self.slope_run_m is not None and self.slope_run_m < 0.0:
            raise ValueError(f"Slab.slope_run_m must be >= 0 or None, got {self.slope_run_m}")
        if self.slope_start_m is not None:
            if self.slope_start_m < 0.0:
                raise ValueError(
                    f"Slab.slope_start_m must be >= 0 or None, got {self.slope_start_m}")
            if self.slope_run_m is None:
                raise ValueError("Slab.slope_start_m requires slope_run_m")
            if self.slope_start_m >= self.thickness_m:
                raise ValueError(
                    f"Slab.slope_start_m must be below thickness_m "
                    f"({self.thickness_m}), got {self.slope_start_m}")


@dataclass(frozen=True)
class BarInstance:
    """One physical bar produced by a mesh (a clipped segment counts as one)."""

    mark: str                       # schedule mark after grouping
    mesh_index: int                 # index of the source mesh in the input list
    direction: str                  # "X" or "Y"
    bar_type: BarType
    centreline_m: tuple[tuple[float, float], ...]  # polyline of plan coordinates
    polyline_m: tuple[tuple[float, float, float], ...]  # 3D drawing polyline incl. extensions/hooks
    z_m: float                      # centreline height above slab bottom
    plan_length_m: float            # clipped length + extensions (metres)
    cutting_length_m: float         # final cut length incl. hooks/laps (metres)
    weight_kg: float                # cutting_length * unit mass (unrounded)


@dataclass(frozen=True)
class ScheduleRow:
    """One row of the bar schedule: identical bars grouped into one mark."""

    mark: str
    bar_type_name: str
    diameter_mm: float
    cutting_length_m: float  # rounded UP to 10 mm for ordering/fabrication
    quantity: int
    total_length_m: float    # sum of UNROUNDED cutting lengths
    total_weight_kg: float   # from unrounded lengths


@dataclass(frozen=True)
class MeshSubtotal:
    mesh_index: int
    bar_count: int
    total_length_m: float
    total_weight_kg: float
    effective_spacing_m: float = 0.0  # spacing actually used (derived span/n_bars in count mode)


@dataclass(frozen=True)
class CalculationResult:
    instances: list[BarInstance] = field(default_factory=list)
    subtotals: list[MeshSubtotal] = field(default_factory=list)
    rows: list[ScheduleRow] = field(default_factory=list)
    grand_total_length_m: float = 0.0
    grand_total_weight_kg: float = 0.0
    slab_area_m2: float = 0.0
    reinforcement_ratio_kg_per_m2: float = 0.0
