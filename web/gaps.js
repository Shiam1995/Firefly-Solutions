/* Firefly Survey — national fire-cover gaps.
   Two different gaps over the same ~5 km grid, three ways of looking at them. */

const $ = (id) => document.getElementById(id);
const fmtKm = (k) => Math.round(k).toLocaleString("en-GB") + " km²";
const CELL_KM2 = 25;                       // 5 km x 5 km
const COUNTRY = { E: "England", S: "Scotland", W: "Wales", N: "Northern Ireland" };

/* Station dots are shaded dark-to-light by how quickly a crew can actually move.
   Dark = someone is already on station; pale = they have to get there first. */
const CREW = [
  ["Wholetime", "#12161c", "crew on station 24/7"],
  ["Mixed", "#3d4b5c", "wholetime by day, on-call at night"],
  ["On-Call", "#8b97a5", "crew respond from home or work"],
  ["Unknown", "#b9c4d0", "Scotland, Wales and NI — crewing not published"],
];

/* Severity = the fraction of a cell that the gap applies to, in five plain steps.
   Discrete bands read far better on a projector than a continuous ramp. */
const STEPS = [
  { t: 0.15, c: "#1f9d55", label: "Covered" },
  { t: 0.40, c: "#8cc63f", label: "Mostly covered" },
  { t: 0.65, c: "#f0a202", label: "Patchy" },
  { t: 0.85, c: "#e2601b", label: "Mostly uncovered" },
  { t: 1.01, c: "#a8180d", label: "No cover at all" },
];

const GAPS = {
  service: {
    btn: "g-service",
    sev: (p) => 1 - p.a15,
    cap: "of UK land has no fire station within 15 minutes",
    sub: "Drive time on the real road network from every fire station in the UK. " +
         "Call handling and turnout come on top of this, so the real wait is longer.",
    legend: "How much of each square is more than 15 minutes from any fire station.",
    scope: null,
  },
  crew: {
    btn: "g-crew",
    sev: (p) => (p.c === "E" ? 1 - p.f10 : null),
    cap: "of England's land has no full-time fire crew within 10 minutes",
    sub: "On-call firefighters respond from home or work, so the appliance only moves once " +
         "they reach the station. This counts land, not people: wholetime crews sit where the " +
         "population is, which is exactly why the countryside waits longer.",
    legend: "How much of each square is more than 10 minutes from a wholetime or mixed-crewed station.",
    scope: "England only — crewing type is published for English stations. " +
           "Scotland, Wales and NI stations come from OpenStreetMap without a crewing " +
           "model, so this gap is left blank there rather than guessed.",
  },
};

/* Deep-linkable state: gaps.html?gap=crew&view=smooth&stations=on
   Handy for a pitch - jump straight to the slide you want. */
const params = new URLSearchParams(location.search);
let gapKey = GAPS[params.get("gap")] ? params.get("gap") : "service";
let viewMode = ["squares", "smooth", "plain"].includes(params.get("view")) ? params.get("view") : "squares";
let showStations = params.get("stations") === "on";
let grid = null, stationsFC = null, meta = {};

let hasMap = true;
let map = null;
try {
  map = new maplibregl.Map({
  container: "map",
  style: {
    version: 8,
    sources: {
      base: {
        type: "raster",
        tiles: ["https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png",
                "https://b.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png"],
        tileSize: 256,
        attribution: '© OpenStreetMap contributors © CARTO · stations: MHCLG (OGL) + OSM · routing: Valhalla/FOSSGIS',
      },
    },
    layers: [{ id: "base", type: "raster", source: "base" }],
  },
    center: [-3.4, 54.6],
    zoom: 4.9,
    maxZoom: 13,
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }));
} catch (e) {
  /* No WebGL. The map is the centrepiece, but the numbers are the argument -
     still load them, and say plainly why there is no map. */
  hasMap = false;
  console.warn("map unavailable:", e.message);
}

function toast(m, ms = 2600) {
  const t = $("toast");
  t.textContent = m; t.style.display = m ? "block" : "none";
  clearTimeout(toast._t);
  if (m && ms) toast._t = setTimeout(() => (t.style.display = "none"), ms);
}

if (!hasMap) {
  $("map").innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;padding:40px">
    <div style="max-width:470px;color:#5b6672;text-align:center">
      <b style="color:#12161c;font-size:16px">The map needs WebGL, which this browser has switched off.</b><br><br>
      Enable hardware acceleration in <code>chrome://settings/system</code> (or check
      <code>chrome://gpu</code>) and reload. Every figure on this page is still live below.</div></div>`;
}

/* Severity -> colour, as a MapLibre step expression over a computed property. */
function colorExpr() {
  const sev = gapKey === "service"
    ? ["-", 1, ["get", "a15"]]
    : ["-", 1, ["get", "f10"]];
  const e = ["step", sev, STEPS[0].c];
  for (let i = 1; i < STEPS.length; i++) e.push(STEPS[i - 1].t, STEPS[i].c);
  return e;
}

async function loadData() {
  toast("Loading national grid…", 0);
  try {
    [grid, stationsFC] = await Promise.all([
      fetch("data/uk_grid.geojson").then((r) => { if (!r.ok) throw new Error("uk_grid " + r.status); return r.json(); }),
      fetch("data/uk_stations.geojson").then((r) => r.ok ? r.json() : { type: "FeatureCollection", features: [] }),
    ]);
  } catch (e) {
    toast("Could not load data: " + e.message, 0);
    return;
  }
  meta = { covered: grid.stations_covered, total: grid.stations_total, cell: grid.cell_km };

  if (!hasMap) { wireControls(); apply(); toast(""); return; }

  map.addSource("grid", { type: "geojson", data: grid });
  map.addLayer({
    id: "squares", source: "grid", type: "fill",
    paint: { "fill-color": colorExpr(), "fill-opacity": 0.72, "fill-outline-color": "rgba(255,255,255,.35)" },
  });

  // Smooth view: same numbers, rendered as a soft surface instead of tiles.
  map.addSource("pts", {
    type: "geojson",
    data: { type: "FeatureCollection", features: grid.features.map((f) => ({
      type: "Feature", geometry: { type: "Point", coordinates: [f.properties.x, f.properties.y] },
      properties: f.properties })) },
  });
  map.addLayer({
    id: "smooth", source: "pts", type: "heatmap", layout: { visibility: "none" },
    paint: {
      "heatmap-weight": gapKey === "service" ? ["-", 1, ["get", "a15"]] : ["-", 1, ["get", "f10"]],
      "heatmap-intensity": 1,
      "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 4, 13, 8, 40, 12, 90],
      "heatmap-opacity": 0.78,
      "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"],
        0, "rgba(31,157,85,0)", 0.15, "rgba(31,157,85,.55)", 0.35, "#8cc63f",
        0.55, "#f0a202", 0.75, "#e2601b", 1, "#a8180d"],
    },
  });

  map.addSource("stations", { type: "geojson", data: stationsFC });
  map.addLayer({
    id: "stations", source: "stations", type: "circle", layout: { visibility: "none" },
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, 2, 10, 6],
      "circle-color": ["match", ["get", "crew"],
        "Wholetime", "#12161c", "Mixed", "#3d4b5c", "On-Call", "#8b97a5", "#b9c4d0"],
      "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 5, 0.4, 10, 1.2],
      "circle-stroke-color": "#fff",
    },
  });

  wireControls();
  wireMap();
  apply();
  toast("");
}

if (hasMap) map.on("load", loadData); else loadData();

function syncControls() {
  $("g-service").classList.toggle("on", gapKey === "service");
  $("g-crew").classList.toggle("on", gapKey === "crew");
  $("viewseg").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.v === viewMode));
  $("stseg").querySelectorAll("button").forEach((b) =>
    b.classList.toggle("on", (b.dataset.s === "on") === showStations));
}

function wireControls() {
  syncControls();
  $("g-service").onclick = () => setGap("service");
  $("g-crew").onclick = () => setGap("crew");
  $("viewseg").querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      $("viewseg").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
      b.classList.add("on"); viewMode = b.dataset.v; apply();
    };
  });
  $("stseg").querySelectorAll("button").forEach((b) => {
    b.onclick = () => {
      $("stseg").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
      b.classList.add("on"); showStations = b.dataset.s === "on"; apply();
    };
  });

}

function wireMap() {
  const pop = new maplibregl.Popup({ closeButton: false, offset: 8 });
  map.on("click", "squares", (e) => {
    const p = e.features[0].properties;
    const pctAny = Math.round((1 - p.a15) * 100);
    const crew = p.c === "E" ? `${Math.round((1 - p.f10) * 100)}%` : "not published";
    pop.setLngLat(e.lngLat).setHTML(
      `<h4>${COUNTRY[p.c] || "UK"} · ${CELL_KM2} km² square</h4>
       <div class="kv"><span>More than 15 min from any station</span><b>${pctAny}%</b></div>
       <div class="kv"><span>More than 10 min from a full-time crew</span><b>${crew}</b></div>
       <div class="kv"><span>Reached within 5 min</span><b>${Math.round(p.a5 * 100)}%</b></div>`
    ).addTo(map);
  });
  map.on("mouseenter", "squares", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "squares", () => (map.getCanvas().style.cursor = ""));
  map.on("click", "stations", (e) => {
    const p = e.features[0].properties;
    pop.setLngLat(e.lngLat).setHTML(
      `<h4>${p.name}</h4><div class="kv"><span>${p.frs}</span></div>
       <div class="kv"><span>Crewing</span><b>${p.crew === "Unknown" ? "not published" : p.crew}</b></div>`).addTo(map);
  });
}

function setGap(k) {
  gapKey = k;
  $("g-service").classList.toggle("on", k === "service");
  $("g-crew").classList.toggle("on", k === "crew");
  apply();
}

function apply() {
  const g = GAPS[gapKey];
  if (hasMap && map.getLayer("squares")) drawMap();

  // ---- headline ----("squares", "fill-color", colorExpr());
  const cells = grid.features.filter((f) => gapKey !== "crew" || f.properties.c === "E");
  const sev = cells.map((f) => g.sev(f.properties)).filter((v) => v != null);
  const gapArea = sev.reduce((s, v) => s + v, 0) * CELL_KM2;
  const totArea = sev.length * CELL_KM2;
  $("s-pct").textContent = totArea ? ((gapArea / totArea) * 100).toFixed(0) + "%" : "—";
  $("s-cap").textContent = g.cap;
  $("s-sub").textContent = g.sub;

  const worst = sev.filter((v) => v >= 0.85).length * CELL_KM2;
  $("s-rows").innerHTML =
    `<div class="r"><span>Land in the gap</span><b>${fmtKm(gapArea)}</b></div>` +
    `<div class="r"><span>With no cover at all</span><b>${fmtKm(worst)}</b></div>` +
    `<div class="r"><span>Fire stations counted</span><b>${(meta.covered || 0).toLocaleString()}</b></div>` +
    (gapKey === "service" ? countryRows() : "");

  // ---- legend ----
  $("l-title").textContent = "How bad is the gap?";
  $("l-rows").innerHTML = STEPS.map((s, i) => {
    const lo = i === 0 ? 0 : STEPS[i - 1].t;
    const hi = Math.min(s.t, 1);
    return `<div class="lrow"><span class="sw" style="background:${s.c}"></span>
      <span>${s.label} <span style="color:var(--dim)">${Math.round(lo * 100)}–${Math.round(hi * 100)}%</span></span></div>`;
  }).join("");
  $("l-foot").textContent = g.legend;

  // Station dots only get a key when they are actually on screen.
  if (showStations) {
    $("l-rows").innerHTML +=
      `<div style="margin-top:10px;padding-top:9px;border-top:1px solid var(--line)">
         <div class="lt" style="margin-bottom:7px">Fire stations — how they are crewed</div>` +
      CREW.map(([n, c, d]) =>
        `<div class="lrow"><span style="width:26px;display:flex;justify-content:center;flex:none">
           <span style="width:11px;height:11px;border-radius:50%;background:${c};
             border:1px solid rgba(0,0,0,.15)"></span></span>
         <span>${n === "Unknown" ? "Not known" : n}
           <span style="color:var(--dim)">— ${d}</span></span></div>`).join("") +
      `</div>`;
  }

  const w = $("warn");
  const partial = meta.covered < meta.total;
  const notes = [g.scope, partial
    ? `Partial data: ${meta.covered.toLocaleString()} of ${meta.total.toLocaleString()} stations routed so far. ` +
      `Coverage will improve as the rest finish.` : null].filter(Boolean);
  w.style.display = notes.length ? "block" : "none";
  w.innerHTML = notes.join("<br><br>");
}

function drawMap() {
  map.setPaintProperty("squares", "fill-color", colorExpr());
  map.setFilter("squares", gapKey === "crew" ? ["==", ["get", "c"], "E"] : null);
  map.setPaintProperty("smooth", "heatmap-weight",
    gapKey === "service" ? ["-", 1, ["get", "a15"]] : ["-", 1, ["get", "f10"]]);
  map.setFilter("smooth", gapKey === "crew" ? ["==", ["get", "c"], "E"] : null);
  map.setLayoutProperty("squares", "visibility", viewMode === "squares" ? "visible" : "none");
  map.setLayoutProperty("smooth", "visibility", viewMode === "smooth" ? "visible" : "none");
  map.setLayoutProperty("stations", "visibility", showStations ? "visible" : "none");
}

function countryRows() {
  const by = {};
  for (const f of grid.features) {
    const p = f.properties;
    (by[p.c] = by[p.c] || { gap: 0, n: 0 }).gap += (1 - p.a15);
    by[p.c].n++;
  }
  return Object.entries(by).filter(([k]) => COUNTRY[k])
    .sort((a, b) => b[1].gap / b[1].n - a[1].gap / a[1].n)
    .map(([k, v]) => `<div class="r"><span style="color:var(--dim)">${COUNTRY[k]}</span>` +
      `<b>${((v.gap / v.n) * 100).toFixed(0)}%</b></div>`).join("");
}
