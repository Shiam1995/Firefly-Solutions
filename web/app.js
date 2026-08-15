/* Firefly Survey — fire cover gap map.
   Everything except user-placed hub isochrones is precomputed static GeoJSON
   (see ../scripts). Hub placement calls Valhalla live: it is the interactive
   centrepiece, so it should feel live. */

const VALHALLA = "https://valhalla1.openstreetmap.de/isochrone";
const BAND_COLOR = { 5: "#ffd166", 10: "#f4845f", 15: "#9d4edd" };
const HEADLINE_BAND = 10;

/* A drone hub's reach is a flight radius, not a road isochrone. Fixed-wing
   survey cruise ~90 km/h (Windracers ULTRA, the Lancashire FRS trial airframe,
   cruises about this). The road isochrone is still drawn for each hub - the
   gap between what flies there in 10 min and what drives there in 10 min is
   the entire argument. */
const DRONE_KMH = 90;
const flightRadiusKm = (min) => (DRONE_KMH / 60) * min;

const $ = (id) => document.getElementById(id);
const fmtHa = (ha) =>
  ha >= 100000 ? (ha / 1000).toFixed(0) + "k ha" :
  ha >= 1000 ? (ha / 1000).toFixed(1) + "k ha" : Math.round(ha) + " ha";

let grid = [];        // {lon,lat,r,b5,b10,b15}: at-risk ha, split by the road
                      // drive-time band that reaches it. r - b5 - b10 - b15 = unreached.
let hubs = [];        // {id,lon,lat,name,iso}
let hubSeq = 0;
let placing = false;

function fatal(html) {
  document.getElementById("map").innerHTML =
    `<div style="display:flex;height:100%;align-items:center;justify-content:center;padding:40px">
       <div style="max-width:460px;color:#8b949e;font-size:14px;line-height:1.6">${html}</div></div>`;
}

/* MapLibre needs WebGL. Fail loudly rather than showing a black rectangle -
   a blank screen mid-demo is the worst possible failure mode. */
if (!document.createElement("canvas").getContext("webgl") &&
    !document.createElement("canvas").getContext("experimental-webgl")) {
  fatal(`<b style="color:#e6edf3">WebGL is unavailable in this browser.</b><br><br>
    The map needs WebGL to render. Enable hardware acceleration
    (chrome://settings/system) or check <b>chrome://gpu</b>, then reload.<br><br>
    All layer data is still served correctly from <code>data/</code>.`);
  throw new Error("WebGL unavailable");
}

const map = new maplibregl.Map({
  container: "map",
  style: {
    version: 8,
    sources: {
      carto: {
        type: "raster",
        tiles: ["https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
                "https://b.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png"],
        tileSize: 256,
        attribution: '© OpenStreetMap contributors © CARTO',
      },
    },
    layers: [{ id: "carto", type: "raster", source: "carto" }],
  },
  center: [-2.1, 51.05],
  zoom: 8.1,
  maxZoom: 15,
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
map.addControl(new maplibregl.ScaleControl({ unit: "metric" }));

function toast(msg, ms = 2600) {
  const t = $("toast");
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(toast._t);
  if (ms) toast._t = setTimeout(() => (t.style.display = "none"), ms);
}

const getJSON = (u) => fetch(u).then((r) => {
  if (!r.ok) throw new Error(`${u}: ${r.status}`);
  return r.json();
});

map.on("load", async () => {
  toast("Loading layers…", 0);
  let stations, urban, iso, hotspots, fuel, riskgrid;
  try {
    [stations, urban, iso, hotspots, fuel, riskgrid] = await Promise.all([
      getJSON("data/stations.geojson"),
      getJSON("data/urban.geojson"),
      getJSON("data/isochrones.geojson"),
      getJSON("data/hotspots.geojson"),
      getJSON("data/fuel.geojson").catch(() => empty()),
      getJSON("data/riskgrid.geojson").catch(() => empty()),
    ]);
  } catch (e) {
    toast("Failed to load data: " + e.message, 0);
    return;
  }

  add("fuel", fuel, {
    id: "fuel", type: "fill", paint: {
      "fill-color": ["interpolate", ["linear"], ["get", "w"],
        0.4, "#5c3b1e", 0.6, "#9c4a2a", 0.85, "#d4552f", 1.0, "#f0673a"],
      "fill-opacity": 0.55,
    },
  });

  add("urban", urban, {
    id: "urban", type: "fill",
    paint: { "fill-color": "#4a5568", "fill-opacity": 0.5,
             "fill-outline-color": "#68758a" },
  });

  add("iso", iso, [
    { id: "iso-fill", type: "fill", paint: {
        "fill-color": ["match", ["get", "minutes"], 5, BAND_COLOR[5], 10, BAND_COLOR[10], BAND_COLOR[15]],
        "fill-opacity": ["match", ["get", "minutes"], 5, 0.30, 10, 0.20, 0.12] } },
    { id: "iso-line", type: "line", paint: {
        "line-color": ["match", ["get", "minutes"], 5, BAND_COLOR[5], 10, BAND_COLOR[10], BAND_COLOR[15]],
        "line-width": 0.6, "line-opacity": 0.5 } },
  ]);

  add("grid", riskgrid, {
    id: "grid", type: "circle", paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 2, 12, 9],
      "circle-color": ["interpolate", ["linear"],
        ["/", ["+", ["get", "b5"], ["get", "b10"]], ["max", ["get", "r"], 1]],
        0, "#ff4d3d", 0.35, BAND_COLOR[15], 0.7, BAND_COLOR[10], 1, BAND_COLOR[5]],
      "circle-opacity": ["interpolate", ["linear"], ["get", "r"], 0, 0.15, 200, 0.85],
      "circle-stroke-width": 0,
    },
  });
  map.setLayoutProperty("grid", "visibility", "none");

  add("hubair", empty(), [
    { id: "hubair-fill", type: "fill", paint: { "fill-color": "#3ba7ff",
        "fill-opacity": ["match", ["get", "minutes"], 5, 0.22, 10, 0.14, 0.08] } },
    { id: "hubair-line", type: "line", paint: { "line-color": "#3ba7ff", "line-width": 1.4 } },
  ]);
  add("hubroad", empty(), [
    { id: "hubroad-line", type: "line", paint: { "line-color": "#ffffff", "line-width": 1.4,
        "line-dasharray": [2, 2], "line-opacity": 0.8 } },
  ]);

  add("stations", stations, {
    id: "stations", type: "circle", paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 3, 12, 7],
      "circle-color": ["case", ["get", "core"], "#ffffff", "#9aa4b2"],
      "circle-stroke-width": 1.2, "circle-stroke-color": "#0d1117",
    },
  });

  add("hotspots", hotspots, {
    id: "hotspots", type: "circle", paint: {
      "circle-radius": ["interpolate", ["linear"], ["get", "frp"], 0, 4, 30, 12],
      "circle-color": "#ff4d3d", "circle-opacity": 0.8,
      "circle-stroke-width": 1, "circle-stroke-color": "#ffcdb8",
    },
  });

  add("hubs", empty(), {
    id: "hubs", type: "circle", paint: {
      "circle-radius": 8, "circle-color": "#3ba7ff",
      "circle-stroke-width": 2.5, "circle-stroke-color": "#ffffff",
    },
  });

  $("nst").textContent = stations.features.length;
  $("nhs").textContent = hotspots.features.length;

  grid = riskgrid.features.map((f) => ({
    lon: f.geometry.coordinates[0], lat: f.geometry.coordinates[1],
    r: f.properties.r, b5: f.properties.b5, b10: f.properties.b10, b15: f.properties.b15,
  }));
  if (!grid.length) toast("Risk grid missing — run scripts/06_riskgrid.py", 5000);
  else toast("");

  wireToggles();
  wireDaySlider(hotspots);
  wireHubs();
  wirePopups();
  recompute();
});

function empty() { return { type: "FeatureCollection", features: [] }; }

function add(src, data, layers) {
  map.addSource(src, { type: "geojson", data });
  for (const l of [].concat(layers)) map.addLayer({ source: src, ...l });
}

/* ---------- layer toggles ---------- */
function wireToggles() {
  const pairs = { "l-fuel": ["fuel"], "l-urban": ["urban"], "l-stations": ["stations"],
                  "l-hotspots": ["hotspots"], "l-grid": ["grid"] };
  for (const [box, ids] of Object.entries(pairs)) {
    $(box).onchange = (e) =>
      ids.forEach((id) => map.setLayoutProperty(id, "visibility", e.target.checked ? "visible" : "none"));
  }
  const bandBoxes = [5, 10, 15].map((m) => $("b-" + m));
  const applyBands = () => {
    const on = [5, 10, 15].filter((m) => $("b-" + m).checked);
    const filter = on.length ? ["in", ["get", "minutes"], ["literal", on]] : ["==", ["get", "minutes"], -1];
    map.setFilter("iso-fill", filter);
    map.setFilter("iso-line", filter);
  };
  bandBoxes.forEach((b) => (b.onchange = applyBands));
}

/* ---------- hotspot day replay ---------- */
function wireDaySlider(hotspots) {
  const dates = [...new Set(hotspots.features.map((f) => f.properties.date))].sort();
  const slider = $("day");
  if (!dates.length) { $("daysec").style.display = "none"; return; }
  slider.max = dates.length;
  slider.value = dates.length;
  const apply = () => {
    const i = +slider.value;
    if (i >= dates.length) {
      map.setFilter("hotspots", null);
      $("daylbl").textContent = `· all ${dates.length} days`;
    } else {
      map.setFilter("hotspots", ["==", ["get", "date"], dates[i]]);
      $("daylbl").textContent = "· " + dates[i];
    }
  };
  slider.oninput = apply;
  apply();
}

/* ---------- coverage scoring ---------- */
/* Baseline coverage comes from the precomputed road bands. A hub that reaches a
   cell inside the headline flight time covers that whole cell, so its
   contribution is whatever the roads were not already reaching. */
const unreachedHa = (c) => c.r - c.b5 - c.b10;
const hubReaches = (c) => hubs.some((h) => (h.cover.get(c) ?? 99) <= HEADLINE_BAND);

function tally() {
  let s5 = 0, s10 = 0, s15 = 0, sNone = 0, sHub = 0, tot = 0;
  for (const c of grid) {
    tot += c.r;
    s5 += c.b5; s10 += c.b10;
    const rest15 = c.b15, restNone = c.r - c.b5 - c.b10 - c.b15;
    if (hubReaches(c)) sHub += rest15 + restNone;
    else { s15 += rest15; sNone += restNone; }
  }
  return { s5, s10, s15, sNone, sHub, tot, covered: s5 + s10 + sHub };
}

function recompute() {
  if (!grid.length) return;
  const t = tally();
  const pct = t.tot ? (t.covered / t.tot) * 100 : 0;

  $("pct").textContent = pct.toFixed(1) + "%";
  $("pctsub").textContent = hubs.length
    ? `within ${HEADLINE_BAND} min of a fire station or drone hub`
    : `within ${HEADLINE_BAND} min drive of a fire station`;
  $("gap").textContent = fmtHa(t.tot - t.covered);
  $("tot").textContent = fmtHa(t.tot);
  $("bar").innerHTML = [
    [t.s5, BAND_COLOR[5]], [t.s10, BAND_COLOR[10]], [t.sHub, "#3ba7ff"],
    [t.s15, BAND_COLOR[15]], [t.sNone, "#ff4d3d"],
  ].map(([v, c]) => `<i style="width:${t.tot ? (v / t.tot) * 100 : 0}%;background:${c}"></i>`).join("");

  if (recompute.base == null) recompute.base = pct;
  const d = pct - recompute.base;
  $("hubnote").innerHTML = hubs.length
    ? `<b style="color:var(--ok)">+${d.toFixed(1)} pts</b> from ${hubs.length} hub${hubs.length > 1 ? "s" : ""} — ` +
      `${fmtHa(t.sHub)} of at-risk land brought inside ${HEADLINE_BAND} minutes.`
    : "Each hub is scored on <b>flight</b> reach and re-scores coverage.";
}

/* ---------- hub placement ---------- */
async function fetchIso(lat, lon) {
  const q = {
    locations: [{ lat, lon }], costing: "auto",
    contours: [{ time: 5 }, { time: 10 }, { time: 15 }],
    polygons: true, denoise: 0.4, generalize: 60,
  };
  const r = await fetch(VALHALLA + "?json=" + encodeURIComponent(JSON.stringify(q)));
  if (!r.ok) throw new Error("routing service returned " + r.status);
  return r.json();
}

const KM_PER_DEG_LAT = 110.574;
function distKm(lon1, lat1, lon2, lat2) {
  const dy = (lat2 - lat1) * KM_PER_DEG_LAT;
  const dx = (lon2 - lon1) * 111.320 * Math.cos(((lat1 + lat2) / 2) * Math.PI / 180);
  return Math.hypot(dx, dy);
}

/* Which flight-time band does this hub put each cell in? */
function droneCover(lon, lat) {
  const cover = new Map();
  for (const c of grid) {
    const d = distKm(lon, lat, c.lon, c.lat);
    for (const m of [5, 10, 15]) {
      if (d <= flightRadiusKm(m)) { cover.set(c, m); break; }
    }
  }
  return cover;
}

async function addHub(lon, lat, name) {
  const cover = droneCover(lon, lat);
  const hub = { id: ++hubSeq, lon, lat, name: name || `Hub ${hubSeq}`, cover, roadPolys: [], roadHa: null };
  hubs.push(hub);
  redrawHubs();
  recompute();

  // Road comparison overlay: how far can an engine actually drive in the same time?
  toast("Hub placed — routing the road comparison…", 0);
  try {
    const iso = await fetchIso(lat, lon);
    hub.roadPolys = iso.features
      .filter((f) => f.geometry.type.includes("Polygon"))
      .map((f) => ({ minutes: +f.properties.contour, geom: f }))
      .sort((a, b) => a.minutes - b.minutes);
    let roadHa = 0;
    for (const c of grid) {
      for (const p of hub.roadPolys) {
        if (p.minutes > HEADLINE_BAND) break;
        if (turf.booleanPointInPolygon(turf.point([c.lon, c.lat]), p.geom)) { roadHa += c.r; break; }
      }
    }
    hub.roadHa = roadHa;
    redrawHubs();
    recompute();
    toast("");
  } catch (e) {
    toast("Road comparison unavailable (" + e.message + ") — air coverage still scored", 4000);
  }
}

function airHa(hub) {
  let ha = 0;
  for (const [c, m] of hub.cover) if (m <= HEADLINE_BAND) ha += unreachedHa(c);
  return ha;
}

function redrawHubs() {
  map.getSource("hubs").setData({
    type: "FeatureCollection",
    features: hubs.map((h) => ({
      type: "Feature", geometry: { type: "Point", coordinates: [h.lon, h.lat] },
      properties: { name: h.name },
    })),
  });
  map.getSource("hubair").setData({
    type: "FeatureCollection",
    features: hubs.flatMap((h) => [15, 10, 5].map((m) =>
      turf.circle([h.lon, h.lat], flightRadiusKm(m), { steps: 96, units: "kilometers",
        properties: { minutes: m, hub: h.name } }))),
  });
  map.getSource("hubroad").setData({
    type: "FeatureCollection",
    features: hubs.flatMap((h) => h.roadPolys.map((p) => ({
      type: "Feature", geometry: p.geom.geometry,
      properties: { minutes: p.minutes, hub: h.name },
    }))),
  });
  $("hubs").innerHTML = hubs.map((h) => {
    const air = airHa(h);
    const road = h.roadHa == null ? "routing…" : fmtHa(h.roadHa);
    return `<div class="hubitem"><span>${h.name}</span>
      <span class="sub">air ${fmtHa(air)} · road ${road}</span></div>`;
  }).join("");
}

function wireHubs() {
  $("place").onclick = () => {
    placing = !placing;
    map.getCanvas().classList.toggle("placing", placing);
    $("place").textContent = placing ? "Click the map… (click here to cancel)"
                                     : "+ Click the map to place a hub";
  };
  map.on("click", (e) => {
    if (!placing) return;
    placing = false;
    map.getCanvas().classList.remove("placing");
    $("place").textContent = "+ Click the map to place a hub";
    addHub(e.lngLat.lng, e.lngLat.lat);
  });
  $("clear").onclick = () => {
    hubs = []; hubSeq = 0;
    redrawHubs(); recompute();
  };
  $("suggest").onclick = async () => {
    const btn = $("suggest");
    btn.disabled = true; btn.textContent = "Scoring uncovered risk…";
    try {
      const best = greedyCandidate();
      if (!best) { toast("No uncovered risk left to cover", 3000); return; }
      map.easeTo({ center: [best.lon, best.lat], zoom: Math.max(map.getZoom(), 8.5) });
      await addHub(best.lon, best.lat, `Hub ${hubSeq + 1} (greedy)`);
    } finally {
      btn.disabled = false; btn.textContent = "Suggest best hub (greedy)";
    }
  };
}

/* Greedy: place the next hub where a 10-minute flight radius picks up the most
   at-risk land that nothing currently reaches in 10 minutes. Because drone reach
   is a radius, this is exact and needs no routing calls - the search is free. */
function greedyCandidate() {
  const R = flightRadiusKm(HEADLINE_BAND);
  const open = grid.filter((c) => !hubReaches(c) && unreachedHa(c) > 0);
  if (!open.length) return null;
  let best = null, bestScore = -1;
  for (const c of grid) {
    let s = 0;
    for (const o of open) if (distKm(c.lon, c.lat, o.lon, o.lat) <= R) s += unreachedHa(o);
    if (s > bestScore) { bestScore = s; best = c; }
  }
  return best;
}

/* ---------- popups ---------- */
function wirePopups() {
  const pop = new maplibregl.Popup({ closeButton: false, offset: 10 });
  map.on("click", "stations", (e) => {
    if (placing) return;
    const p = e.features[0].properties;
    pop.setLngLat(e.lngLat).setHTML(
      `<b>${p.name}</b><br>${p.frs} · ${p.type}<br><span style="color:#8b949e">${p.address}</span>`).addTo(map);
  });
  map.on("click", "hotspots", (e) => {
    if (placing) return;
    const p = e.features[0].properties;
    pop.setLngLat(e.lngLat).setHTML(
      `<b>VIIRS hotspot</b><br>${p.date} ${String(p.time).padStart(4, "0")} UTC<br>` +
      `FRP ${(+p.frp).toFixed(1)} MW · confidence ${p.conf}`).addTo(map);
  });
  for (const l of ["stations", "hotspots"]) {
    map.on("mouseenter", l, () => !placing && (map.getCanvas().style.cursor = "pointer"));
    map.on("mouseleave", l, () => (map.getCanvas().style.cursor = ""));
  }
}
