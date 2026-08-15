"""Minimal planar geometry helpers (stdlib only)."""

def bbox_of(geom):
    xs, ys = [], []
    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for k in c: walk(k)
    walk(geom["coordinates"])
    return (min(xs), min(ys), max(xs), max(ys))

def _in_ring(x, y, ring):
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]; xj, yj = ring[j]
        if (yi > y) != (yj > y):
            if x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        j = i
    return inside

def point_in_polygon(x, y, geom):
    """Even-odd rule with hole support, for Polygon / MultiPolygon."""
    polys = ([geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"])
    for rings in polys:
        if not rings or not _in_ring(x, y, rings[0]):
            continue
        if not any(_in_ring(x, y, h) for h in rings[1:]):
            return True
    return False

def ring_area_deg(ring):
    """Shoelace area in square degrees (unsigned)."""
    s = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]; x2, y2 = ring[i + 1]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0

class Index:
    """Uniform-grid bbox index: cheap broad-phase for many small polygons."""
    def __init__(self, items, cell=0.02):
        self.cell = cell
        self.buckets = {}
        for it in items:
            x0, y0, x1, y1 = it["bbox"]
            for gx in range(int(x0 / cell), int(x1 / cell) + 1):
                for gy in range(int(y0 / cell), int(y1 / cell) + 1):
                    self.buckets.setdefault((gx, gy), []).append(it)

    def near(self, x, y):
        return self.buckets.get((int(x / self.cell), int(y / self.cell)), ())
