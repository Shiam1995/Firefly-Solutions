"""Static render of the national gap view -> Research/renders/*.png

Not part of the web app. This draws exactly what gaps.html draws, straight from
the same uk_grid.geojson, so the picture can be checked (or dropped in a deck)
without needing a WebGL browser.
"""
import json, math, sys
from PIL import Image, ImageDraw, ImageFont
from config import OUT, ROOT

OUTDIR = ROOT / "Research" / "renders"; OUTDIR.mkdir(parents=True, exist_ok=True)

STEPS = [(0.15, (31, 157, 85)), (0.40, (140, 198, 63)), (0.65, (240, 162, 2)),
         (0.85, (226, 96, 27)), (1.01, (168, 24, 13))]
LABELS = ["Covered", "Mostly covered", "Patchy", "Mostly uncovered", "No cover at all"]

grid = json.loads((OUT / "uk_grid.geojson").read_text())
land = json.loads((OUT / "uk_land.geojson").read_text())

W, H = 1100, 1500
PAD = 30
lons = [f["properties"]["x"] for f in grid["features"]]
lats = [f["properties"]["y"] for f in grid["features"]]
minx, maxx, miny, maxy = min(lons) - .3, max(lons) + .3, min(lats) - .2, max(lats) + .2
lat0 = (miny + maxy) / 2
kx = math.cos(math.radians(lat0))                     # simple equirectangular
sx = (W - 2 * PAD) / ((maxx - minx) * kx)
sy = (H - 2 * PAD) / (maxy - miny)
s = min(sx, sy)
offx = PAD + ((W - 2 * PAD) - (maxx - minx) * kx * s) / 2
offy = PAD + ((H - 2 * PAD) - (maxy - miny) * s) / 2
P = lambda lon, lat: (offx + (lon - minx) * kx * s, H - offy - (lat - miny) * s)

def color(v):
    for t, c in STEPS:
        if v < t:
            return c
    return STEPS[-1][1]

def font(sz, bold=False):
    for p in (f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf",):
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            pass
    return ImageFont.load_default()

def render(key, title, sub, only_england=False, fname="gaps.png"):
    img = Image.new("RGB", (W, H), (244, 247, 250))
    d = ImageDraw.Draw(img, "RGBA")

    for f in land["features"]:                        # coastline
        polys = ([f["geometry"]["coordinates"]] if f["geometry"]["type"] == "Polygon"
                 else f["geometry"]["coordinates"])
        for rings in polys:
            pts = [P(x, y) for x, y in rings[0]]
            if len(pts) > 2:
                d.polygon(pts, fill=(228, 234, 240))

    n = gap = 0
    for f in grid["features"]:
        p = f["properties"]
        if only_england and p["c"] != "E":
            continue
        v = 1 - p[key]
        n += 1; gap += v
        (x0, y0) = P(f["geometry"]["coordinates"][0][0][0], f["geometry"]["coordinates"][0][0][1])
        (x1, y1) = P(f["geometry"]["coordinates"][0][2][0], f["geometry"]["coordinates"][0][2][1])
        d.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)],
                    fill=color(v) + (200,))

    pct = gap / n * 100 if n else 0
    d.rectangle([22, 22, 560, 168], fill=(255, 255, 255, 242), outline=(221, 227, 234))
    d.text((40, 36), f"{pct:.0f}%", font=font(52, True), fill=(224, 54, 42))
    d.text((40, 100), title, font=font(19, True), fill=(18, 22, 28))
    d.text((40, 128), sub, font=font(14), fill=(91, 102, 114))

    ly = H - 190
    d.rectangle([22, ly - 14, 300, H - 26], fill=(255, 255, 255, 242), outline=(221, 227, 234))
    d.text((38, ly - 4), "HOW BAD IS THE GAP?", font=font(12, True), fill=(91, 102, 114))
    for i, (lab, (_, c)) in enumerate(zip(LABELS, STEPS)):
        yy = ly + 22 + i * 26
        d.rectangle([38, yy, 66, yy + 14], fill=c)
        lo = 0 if i == 0 else int(STEPS[i - 1][0] * 100)
        d.text((76, yy - 1), f"{lab}  {lo}-{min(int(STEPS[i][0]*100),100)}%", font=font(13), fill=(18, 22, 28))

    img.save(OUTDIR / fname)
    print(f"{fname}: {pct:.1f}% over {n} cells")

render("a15", "of UK land has no fire station",
       "within 15 minutes' drive  ·  1,950 stations, real road network", False, "uk_no_station.png")
render("f10", "of England's land has no full-time crew",
       "within 10 minutes' drive  ·  wholetime or mixed-crewed only", True, "england_no_crew.png")
