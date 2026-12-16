"""Unit conversion helpers — the ONLY place mm <-> m conversions happen.

Internal computation is always SI (metres, kg). The UI speaks millimetres;
this module converts at that single boundary. Never scatter factors like
/1000 or *1000 anywhere else.
"""
from __future__ import annotations

MM_PER_M = 1000.0


def mm_to_m(value_mm: float) -> float:
    """Convert a length from millimetres (UI/catalog) to metres (SI)."""
    return value_mm / MM_PER_M


def m_to_mm(value_m: float) -> float:
    """Convert a length from metres (SI) to millimetres (UI display)."""
    return value_m * MM_PER_M
