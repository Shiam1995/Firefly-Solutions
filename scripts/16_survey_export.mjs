/* Step 16: export a complete drone survey run -> web/data/survey.json
   Runs exactly the logic in web/drone_scan_prototype.html (same seeded RNG, same
   NDVI model, same boustrophedon path, same detection and flag rules) and writes
   out every cell's result, so the survey exists as data and not only as a
   running page. Deterministic: rerunning gives byte-identical output. */
import { readFileSync, writeFileSync } from "fs";

const THRESHOLD = 0.18;                 // default flag threshold in the UI
const scene = JSON.parse(readFileSync(new URL("../web/data/scene.json", import.meta.url)));

function rng(seed) {                    // same LCG as the prototype
  let s = seed >>> 0;
  return () => (s = (s * 1664525 + 1013904223) >>> 0) / 4294967296;
}
const CLASSES = {
  veg:   [["tree canopy", .93], ["scrub", .88], ["heath vegetation", .9], ["dry grass", .86]],
  bare:  [["bare earth", .84], ["track", .79], ["cleared ground", .81]],
  urban: [["building", .95], ["vehicle", .87], ["road surface", .9]],
  water: [["standing water", .94], ["wetland", .82]],
};
function ndvi(c, r) {
  let w1, drop;
  if (c.k === "water") { w1 = -0.15 + r() * 0.05; drop = 0.01 * r(); }
  else if (c.k === "urban") { w1 = 0.10 + r() * 0.08; drop = 0.02 * r(); }
  else if (c.k === "bare") { w1 = 0.22 + r() * 0.12; drop = 0.03 + 0.05 * r(); }
  else { w1 = 0.52 + 0.30 * c.w + r() * 0.08; drop = 0.04 + 0.07 * r(); }
  return { w1, w3: w1 - drop, drop };
}

const r = rng(20260815);
const cells = scene.cells.map((c) => ({ ...c, ...ndvi(c, r) }));

// two drying anomalies seeded in the highest-fuel heath
const veg = cells.filter((c) => c.k === "veg" && c.w > 0.55);
for (const p of [veg[Math.floor(veg.length * 0.22)], veg[Math.floor(veg.length * 0.68)]].filter(Boolean)) {
  for (const c of cells) {
    const d = Math.hypot(c.x - p.x, c.y - p.y);
    if (d <= 2.2 && c.k === "veg") { const e = 0.30 * (1 - d / 2.6); c.w3 -= e; c.drop += e; }
  }
}

// boustrophedon patrol
const path = [];
for (let y = 0; y < scene.ny; y++) {
  const xs = [...Array(scene.nx).keys()];
  if (y % 2) xs.reverse();
  for (const x of xs) path.push(y * scene.nx + x);
}

const [W, S] = scene.bbox, dlon = (scene.bbox[2] - W) / scene.nx, dlat = (scene.bbox[3] - S) / scene.ny;
const out = [];
let scanned = 0, skipped = 0, detections = 0, flags = 0;

path.forEach((idx, order) => {
  const c = cells[idx];
  const rec = {
    order, x: c.x, y: c.y,
    lon: +(W + (c.x + 0.5) * dlon).toFixed(5),
    lat: +(S + (c.y + 0.5) * dlat).toFixed(5),
    land_cover: c.k, fuel_weight: c.w,
    ndvi_week1: +c.w1.toFixed(3), ndvi_week3: +c.w3.toFixed(3), ndvi_drop: +c.drop.toFixed(3),
  };
  if (c.k === "urban" || c.k === "water") {
    skipped++;
    Object.assign(rec, { action: "skipped", reason: `${c.k} — excluded from risk scoring`,
                         detection: null, flagged: false });
  } else {
    const pool = CLASSES[c.k];
    const pr = rng(c.x * 7919 + c.y * 104729 + 13);
    const [cls, base] = pool[Math.floor(pr() * pool.length)];
    const conf = Math.min(0.99, base + (pr() - 0.5) * 0.1);
    scanned++; detections++;
    const flagged = c.drop > THRESHOLD;
    if (flagged) flags++;
    Object.assign(rec, { action: "scanned", reason: null,
      detection: { class: cls, confidence: +conf.toFixed(3) },
      flagged, flag_reason: flagged ? `NDVI drop ${c.drop.toFixed(2)} exceeds ${THRESHOLD}` : null });
  }
  out.push(rec);
});

writeFileSync(new URL("../web/data/survey.json", import.meta.url), JSON.stringify({
  survey: {
    name: "Firefly Survey — drone scan run",
    place: scene.place, centre: scene.centre, bbox: scene.bbox,
    grid: { nx: scene.nx, ny: scene.ny, cell_m: scene.cell_m,
            extent_km: [scene.nx * scene.cell_m / 1000, scene.ny * scene.cell_m / 1000] },
    patrol: "boustrophedon (lawnmower)", seed: 20260815, flag_threshold_ndvi_drop: THRESHOLD,
    deterministic: true,
  },
  provenance: {
    land_cover: "REAL — OpenStreetMap land cover, ONS built-up areas, OSM water, for this window",
    ndvi: "SYNTHETIC — modelled, not measured. Real Sentinel-2 NDVI for two dates needs a "
        + "Copernicus Data Space account (OAuth), so it is not wired up. Treat ndvi_* fields "
        + "as illustrative; land_cover and the coordinates are real.",
    detection: "SIMULATED — stands in for YOLOv8 output. The Unreal/AirSim build streams "
        + "camera frames to a Python process running the real model.",
  },
  totals: { cells: out.length, scanned, skipped, detections, flags },
  cells: out,
}, null, 2));

console.log(`survey.json: ${out.length} cells | scanned ${scanned} | skipped ${skipped} | flags ${flags}`);
const f = out.filter((c) => c.flagged);
console.log(`flagged cells: ${f.map((c) => `[${c.x},${c.y}]`).join(" ")}`);
console.log(`worst drop: ${Math.max(...out.map((c) => c.ndvi_drop)).toFixed(3)}`);
