"""Shared geometry helpers (re-exported; canonical in contract to avoid cycles)."""
from .contract import _fit

def _fit(points):
    x = np.array([q[0] for q in points], dtype=float)
    y = np.array([q[2] for q in points], dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    return slope, intercept
