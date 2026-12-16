"""Command-line entry point: prints the Case-1 acceptance take-off as a
bar schedule. Run with:  .venv/bin/python cli.py
"""
from __future__ import annotations

from calc import calculate_bars
from model import BarType, Mesh, Slab


def case1_inputs() -> tuple[Slab, list[Mesh]]:
    """Rectangle 6.000 x 4.000 m, t = 150 mm, covers 25 mm, d10 @ 150 mm both
    directions, bottom layer, no hooks/laps/extensions."""
    slab = Slab(
        points_m=[(0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)],
        thickness_m=0.150,
        cover_bottom_m=0.025,
        cover_top_m=0.025,
    )
    d10 = BarType(name="D10", diameter_mm=10.0)
    meshes = [
        Mesh(direction="X", bar_type=d10, spacing_m=0.150),
        Mesh(direction="Y", bar_type=d10, spacing_m=0.150),
    ]
    return slab, meshes


def main() -> None:
    slab, meshes = case1_inputs()
    result = calculate_bars(slab, meshes)

    print("Bar schedule — Case 1 (slab 6.000 x 4.000 m, t=150 mm, covers 25 mm)")
    print("=" * 78)
    print(f"{'Mark':<6} {'Bar':<6} {'Dia(mm)':>8} {'Cut length(m)':>14} {'Qty':>5} "
          f"{'Total len(m)':>13} {'Weight(kg)':>11}")
    print("-" * 78)
    for row in result.rows:
        print(f"{row.mark:<6} {row.bar_type_name:<6} {row.diameter_mm:>8.0f} "
              f"{row.cutting_length_m:>14.3f} {row.quantity:>5d} "
              f"{row.total_length_m:>13.3f} {row.total_weight_kg:>11.2f}")
    print("-" * 78)
    for sub in result.subtotals:
        mesh = meshes[sub.mesh_index]
        print(f"Mesh {sub.mesh_index + 1} ({mesh.direction}, layer {mesh.layer_side}/{mesh.layer_index}): "
              f"{sub.bar_count} bars, {sub.total_length_m:.2f} m, {sub.total_weight_kg:.2f} kg")
    print("-" * 78)
    print(f"Grand total length : {result.grand_total_length_m:.3f} m")
    print(f"Grand total weight : {result.grand_total_weight_kg:.2f} kg")
    print(f"Slab area          : {result.slab_area_m2:.2f} m2")
    print(f"Reinforcement ratio: {result.reinforcement_ratio_kg_per_m2:.2f} kg/m2")


if __name__ == "__main__":
    main()

