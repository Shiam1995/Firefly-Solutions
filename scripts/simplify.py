"""Ramer-Douglas-Peucker simplification + coordinate rounding for GeoJSON.

Pure stdlib: geopandas/shapely are not installed and this is all we need.
Tolerance is in degrees (~0.0002 deg ~= 20 m at UK latitudes).
"""
import math

def _rdp(pts, eps):
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    dx, dy = x2 - x1, y2 - y1
    den = math.hypot(dx, dy)
    imax, dmax = 0, -1.0
    for i in range(1, len(pts) - 1):
        x0, y0 = pts[i]
        d = (abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / den) if den else math.hypot(x0 - x1, y0 - y1)
        if d > dmax:
            imax, dmax = i, d
    if dmax > eps:
        return _rdp(pts[:imax + 1], eps)[:-1] + _rdp(pts[imax:], eps)
    return [pts[0], pts[-1]]

def _ring(ring, eps, nd):
    if len(ring) > 4:
        r = _rdp(ring, eps)
        if len(r) >= 4:
            ring = r
    out, prev = [], None
    for x, y in ring:
        p = [round(x, nd), round(y, nd)]
        if p != prev:
            out.append(p); prev = p
    if len(out) < 3:
        return None
    if out[0] != out[-1]:
        out.append(out[0])
    return out if len(out) >= 4 else None

def simplify_geom(geom, eps=0.0002, nd=5):
    """Returns a simplified geometry, or None if it collapsed to nothing."""
    t = geom["type"]
    if t == "Polygon":
        rings = [r for r in (_ring(r, eps, nd) for r in geom["coordinates"]) if r]
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if t == "MultiPolygon":
        polys = []
        for poly in geom["coordinates"]:
            rings = [r for r in (_ring(r, eps, nd) for r in poly) if r]
            if rings:
                polys.append(rings)
        return {"type": "MultiPolygon", "coordinates": polys} if polys else None
    return geom
