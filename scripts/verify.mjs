/* Headless check of the numbers the map shows, and a real end-to-end test of the
   live hub-placement path (Valhalla call -> coverage delta). Run: node scripts/verify.mjs */
import { readFileSync } from "fs";

const load = (f) => JSON.parse(readFileSync(new URL(`../web/data/${f}`, import.meta.url)));
const inRing = (x, y, r) => {
  let c = false;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
    const [xi, yi] = r[i], [xj, yj] = r[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
};
const pip = (x, y, g) => {
  const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
  return polys.some((rings) => rings.length && inRing(x, y, rings[0]) &&
    !rings.slice(1).some((h) => inRing(x, y, h)));
};

const files = ["stations", "urban", "isochrones", "hotspots", "fuel", "riskgrid"];
for (const f of files) {
  const d = load(f + ".geojson");
  const bad = d.features.filter((x) => !x.geometry || !x.geometry.coordinates);
  console.log(`  ${f.padEnd(11)} ${String(d.features.length).padStart(6)} features` +
    (bad.length ? `  !! ${bad.length} malformed` : ""));
}

const grid = load("riskgrid.geojson").features.map((f) => ({
  lon: f.geometry.coordinates[0], lat: f.geometry.coordinates[1],
  r: f.properties.r, b5: f.properties.b5, b10: f.properties.b10, b15: f.properties.b15,
}));
const sum = (fn) => grid.reduce((s, c) => s + fn(c), 0);
const tot = sum((c) => c.r);
const unreached = (c) => c.r - c.b5 - c.b10;
const base = (sum((c) => c.b5 + c.b10) / tot) * 100;
console.log(`\ntotal at-risk land : ${Math.round(tot).toLocaleString()} ha`);
console.log(`within 10 min      : ${base.toFixed(1)}%`);
console.log(`not reached at all : ${(sum((c) => c.r - c.b5 - c.b10 - c.b15) / tot * 100).toFixed(1)}%`);

// --- hub model: drone flight reach, vs the road isochrone from the same point ---
const DRONE_KMH = 90, HEAD = 10;
const rKm = (m) => (DRONE_KMH / 60) * m;
const distKm = (lo1, la1, lo2, la2) => Math.hypot(
  (lo2 - lo1) * 111.320 * Math.cos(((la1 + la2) / 2) * Math.PI / 180), (la2 - la1) * 110.574);

const openCells = grid.filter((c) => unreached(c) > 0);
let best = null, bs = -1;
for (const c of grid) {
  let s = 0;
  for (const o of openCells) if (distKm(c.lon, c.lat, o.lon, o.lat) <= rKm(HEAD)) s += unreached(o);
  if (s > bs) { bs = s; best = c; }
}
console.log(`\ngreedy hub site    : ${best.lat.toFixed(4)}, ${best.lon.toFixed(4)}`);
console.log(`air reach (10 min) : ${Math.round(bs).toLocaleString()} ha of currently-uncovered at-risk land` +
  `  [radius ${rKm(HEAD)} km]`);

const q = { locations: [{ lat: best.lat, lon: best.lon }], costing: "auto",
  contours: [{ time: 5 }, { time: 10 }, { time: 15 }], polygons: true, denoise: 0.4, generalize: 60 };
const res = await fetch("https://valhalla1.openstreetmap.de/isochrone?json=" + encodeURIComponent(JSON.stringify(q)));
if (!res.ok) { console.log(`road isochrone     : FAILED ${res.status}`); process.exit(1); }
const iso = await res.json();
const polys = iso.features.filter((f) => f.geometry.type.includes("Polygon"))
  .map((f) => ({ m: +f.properties.contour, g: f.geometry })).sort((a, b) => a.m - b.m);
let roadHa = 0;
for (const c of grid) {
  for (const p of polys) {
    if (p.m > HEAD) break;
    if (pip(c.lon, c.lat, p.g)) { roadHa += unreached(c); break; }
  }
}
console.log(`road reach (10 min): ${Math.round(roadHa).toLocaleString()} ha  [live Valhalla, bands ${polys.map(p=>p.m).join("/")}]`);
console.log(`air : road ratio   : ${(bs / Math.max(roadHa, 1)).toFixed(1)}x`);

const after = base + (bs / tot) * 100;
console.log(`\ncoverage with 1 hub: ${base.toFixed(1)}% -> ${after.toFixed(1)}%  (+${(after - base).toFixed(1)} pts)`);
