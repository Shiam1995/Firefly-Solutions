/* UK Wildfire Response Gap Map -- browser side.
 *
 * Per CLAUDE.md this renders pre-baked GeoJSON only. The single live
 * computation is drone hub coverage: "is this gap cell centroid within R km of
 * a hub", which is plain radius maths over a few thousand points and needs no
 * network. Nothing here calls a routing or isochrone API.
 *
 * One control drives the story. Picking a response standard (5/10/15 min)
 * swaps both the gap layer and the coverage polygon together, because they are
 * the same question asked two ways -- having them as independent toggles let
 * you show a 5 min gap layer over 15 min coverage, which means nothing.
 *
 * Big layers (built-up areas at 8.6 MB, coverage polygons) load on first use.
 */

'use strict';

var DATA = '../data/';
var map, hubLayer;

var state = {
  gapCells: [],      // {lat, lon, score, layer} for the active band
  gapLayers: {},     // band -> L.geoJSON
  gapIndex: null,
  band: '15min',
  hubs: [],
  radiusKm: 8,
  years: [],
  yearLayers: {},
  activeYear: null,
  isoLayers: {},
  firms: null,
  drone: null,
  loading: 0,
  gapMissing: false
};

// ---------------------------------------------------------------- utilities

function status(message, warn) {
  var el = document.getElementById('status');
  el.textContent = message;
  el.className = warn ? 'warn' : '';
}

/* Track in-flight fetches so the footer can go back to a resting message when
 * the last one lands. Without the else branch a late background fetch leaves
 * the panel reading "Loading…" forever. */
function busy(delta) {
  state.loading += delta;
  if (state.loading > 0) { status('Loading…'); } else { restStatus(); }
}

function restStatus() {
  if (state.loading > 0) { return; }
  if (state.gapCells.length) {
    status(fmt(state.gapCells.length) + ' gap cells at the ' +
           state.band.replace('min', ' minute') + ' standard');
  } else if (state.gapMissing) {
    status('No gap layer — run fetch_isochrones.py, then compute_gap_layer.py.', true);
  } else {
    status('Ready');
  }
}

function getJSON(path) {
  busy(1);
  return fetch(DATA + path)
    .then(function (response) {
      if (!response.ok) { throw new Error(path + ' -> HTTP ' + response.status); }
      return response.json();
    })
    .finally(function () { busy(-1); });
}

/* Equirectangular distance in km. At UK latitudes and hub radii of tens of km
 * the error against haversine is centimetres, and this runs inside an O(n*m)
 * set-cover loop, so the cheap version is the right call. */
var KM_PER_DEG = 111.32;
function distKm(aLat, aLon, bLat, bLon) {
  var x = (aLon - bLon) * Math.cos((aLat + bLat) * Math.PI / 360);
  var y = aLat - bLat;
  return Math.sqrt(x * x + y * y) * KM_PER_DEG;
}

function fmt(n) { return Math.round(n).toLocaleString('en-GB'); }

// ------------------------------------------------------------------- basemap

var basemap = null;
function setBasemap(on) {
  if (on && !basemap) {
    basemap = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      { maxZoom: 17, attribution: '&copy; OpenStreetMap contributors' });
    basemap.addTo(map);
  } else if (!on && basemap) {
    map.removeLayer(basemap);
    basemap = null;
  }
}

// ------------------------------------------------------------------ gap layer

function gapColour(score) {
  if (score >= 0.85) { return '#c1121f'; }
  if (score >= 0.65) { return '#e8412c'; }
  if (score >= 0.45) { return '#f77f3f'; }
  if (score >= 0.25) { return '#f4b860'; }
  return '#d9cba3';
}

function showBand(band) {
  state.band = band;

  document.querySelectorAll('#band-group button').forEach(function (b) {
    b.classList.toggle('on', b.dataset.band === band);
  });

  Object.keys(state.gapLayers).forEach(function (b) {
    if (b !== band && map.hasLayer(state.gapLayers[b])) {
      map.removeLayer(state.gapLayers[b]);
    }
  });
  Object.keys(state.isoLayers).forEach(function (b) {
    if (b !== band && map.hasLayer(state.isoLayers[b])) {
      map.removeLayer(state.isoLayers[b]);
    }
  });

  renderBandStats();
  if (document.getElementById('ly-iso').checked) { showCoverage(band); }

  if (state.gapLayers[band]) {
    adoptGapLayer(band);
    return;
  }

  var entry = state.gapIndex && state.gapIndex.bands[band];
  var file = entry ? entry.file : 'gap_layer_' + band + '.geojson';

  getJSON(file).then(function (geo) {
    var cells = [];
    var layer = L.geoJSON(geo, {
      style: function (f) {
        return { color: gapColour(f.properties.score), weight: 0.4,
                 fillOpacity: 0.55, fillColor: gapColour(f.properties.score) };
      },
      onEachFeature: function (f, lyr) {
        var p = f.properties;
        lyr.bindPopup('<b>Gap cell</b><br>score ' + p.score.toFixed(2) +
          '<br>' + p.years_burned + ' distinct years burned nearby<br>' +
          fmt(p.burned_ha) + ' ha burned within 2 km');
        cells.push({ lat: p.centroid_lat, lon: p.centroid_lon,
                     score: p.score, layer: lyr });
      }
    });
    layer._cells = cells;
    state.gapLayers[band] = layer;
    if (state.band === band) { adoptGapLayer(band); }
  }).catch(function () {
    state.gapMissing = true;
    document.getElementById('n-gap').textContent = 'missing';
    restStatus();
  });
}

function adoptGapLayer(band) {
  var layer = state.gapLayers[band];
  state.gapCells = layer._cells;
  if (document.getElementById('ly-gap').checked) { layer.addTo(map); }
  document.getElementById('n-gap').textContent = fmt(state.gapCells.length);
  recomputeHubs();
}

function renderBandStats() {
  var el = document.getElementById('band-stats');
  var entry = state.gapIndex && state.gapIndex.bands[state.band];
  if (!entry) { el.innerHTML = ''; return; }
  el.innerHTML =
    '<div><span>Covered by road</span><b>' + fmt(entry.coverage_km2) + ' km²</b></div>' +
    '<div><span>Gap remaining</span><b>' + fmt(entry.gap_km2) + ' km²</b></div>' +
    '<div><span>Gap cells</span><b>' + fmt(entry.cells) + '</b></div>';
}

function showCoverage(band) {
  if (state.isoLayers[band]) { state.isoLayers[band].addTo(map); return; }
  getJSON('isochrones_' + band + '.geojson').then(function (geo) {
    var layer = L.geoJSON(geo, {
      style: { color: '#4a9d7f', weight: 1, fillColor: '#4a9d7f',
               fillOpacity: 0.18 },
      interactive: false
    });
    state.isoLayers[band] = layer;
    if (state.band === band && document.getElementById('ly-iso').checked) {
      layer.addTo(map);
    }
  });
}

// -------------------------------------------------------------- other layers

function loadStations() {
  return getJSON('stations.geojson').then(function (geo) {
    var layer = L.geoJSON(geo, {
      pointToLayer: function (f, latlng) {
        return L.circleMarker(latlng, {
          radius: 3, weight: 1, color: '#7fd1b9', fillColor: '#2f7f66',
          fillOpacity: 0.85
        });
      },
      onEachFeature: function (f, lyr) {
        lyr.bindPopup('<b>' + f.properties.station + '</b><br>' +
                      f.properties.frs + '<br>' + f.properties.type);
      }
    });
    layer.addTo(map);
    document.getElementById('n-stations').textContent = fmt(geo.features.length);
    return layer;
  });
}

/* Hotspots are thermal anomalies, not confirmed fires. A pixel hit again and
 * again all week is almost always a fixed industrial source, so persistent and
 * transient detections are drawn differently rather than both reading as
 * "fire". */
function loadFirms() {
  return getJSON('firms_hotspots.geojson').then(function (geo) {
    document.getElementById('n-firms').textContent = fmt(geo.features.length);
    return L.geoJSON(geo, {
      pointToLayer: function (f, latlng) {
        var persistent = f.properties.persistence >= 10;
        return L.circleMarker(latlng, {
          radius: persistent ? 2 : 4,
          weight: 0,
          fillColor: persistent ? '#8d99ae' : '#ffd166',
          fillOpacity: persistent ? 0.5 : 0.9
        });
      },
      onEachFeature: function (f, lyr) {
        var p = f.properties;
        lyr.bindPopup('<b>' + p.frp_mw + ' MW</b><br>' + p.when + '<br>' +
          p.platform + ', ' + p.confidence + ' confidence<br>' +
          p.persistence + ' detections in this ~1 km cell this week' +
          (p.persistence >= 10
            ? '<br><i>persistent — likely a fixed heat source</i>' : ''));
      }
    });
  });
}

function toggleLayer(checkbox, loader) {
  var layer = null;
  var pending = false;
  checkbox.addEventListener('change', function () {
    if (!checkbox.checked) {
      if (layer) { map.removeLayer(layer); }
      return;
    }
    if (layer) { layer.addTo(map); return; }
    if (pending) { return; }
    pending = true;
    loader().then(function (l) {
      pending = false;
      layer = l;
      if (l && checkbox.checked) { l.addTo(map); }
    }).catch(function () { pending = false; });
  });
}

// ------------------------------------------------------------ wildfire years

function styleFire() {
  return { color: '#ff6b35', weight: 0.6, fillColor: '#ff6b35', fillOpacity: 0.5 };
}

function showYear(index) {
  var entry = state.years[index];
  if (!entry) { return; }
  document.getElementById('year-out').textContent = entry.year;
  document.getElementById('year-stats').textContent =
    fmt(entry.fires) + ' fires, ' + fmt(entry.area_ha) + ' ha burned' +
    (entry.crosscheck ? '  (brief cites ' + entry.crosscheck.brief_fires +
      ' / ' + fmt(entry.crosscheck.brief_area_ha) + ' ha)' : '');

  if (document.getElementById('ly-allyears').checked) { return; }

  Object.keys(state.yearLayers).forEach(function (y) {
    if (Number(y) !== entry.year && map.hasLayer(state.yearLayers[y])) {
      map.removeLayer(state.yearLayers[y]);
    }
  });
  state.activeYear = entry.year;

  if (state.yearLayers[entry.year]) {
    state.yearLayers[entry.year].addTo(map);
    return;
  }
  getJSON(entry.file).then(function (geo) {
    var layer = L.geoJSON(geo, {
      style: styleFire,
      onEachFeature: function (f, lyr) {
        lyr.bindPopup('<b>' + fmt(f.properties.area_ha) + ' ha</b><br>' +
                      f.properties.start);
      }
    });
    state.yearLayers[entry.year] = layer;
    if (state.activeYear === entry.year) { layer.addTo(map); }
  });
}

function showAllYears(on) {
  if (!on) {
    Object.keys(state.yearLayers).forEach(function (y) {
      if (map.hasLayer(state.yearLayers[y])) { map.removeLayer(state.yearLayers[y]); }
    });
    showYear(Number(document.getElementById('year').value));
    return;
  }
  state.years.forEach(function (entry) {
    if (state.yearLayers[entry.year]) {
      state.yearLayers[entry.year].addTo(map);
      return;
    }
    getJSON(entry.file).then(function (geo) {
      var layer = L.geoJSON(geo, { style: styleFire });
      state.yearLayers[entry.year] = layer;
      if (document.getElementById('ly-allyears').checked) { layer.addTo(map); }
    });
  });
}

// -------------------------------------------------------------- drone hubs

function addHub(latlng) {
  var circle = L.circle(latlng, {
    radius: state.radiusKm * 1000,
    color: '#4db8ff', weight: 1.5, fillColor: '#4db8ff', fillOpacity: 0.10
  }).addTo(hubLayer);
  var marker = L.circleMarker(latlng, {
    radius: 5, color: '#ffffff', weight: 2, fillColor: '#4db8ff', fillOpacity: 1
  }).addTo(hubLayer);
  marker.bindPopup('Drone hub<br>' + state.radiusKm + ' km radius<br>' +
                   '<i>click to remove</i>');
  var hub = { lat: latlng.lat, lng: latlng.lng, marker: marker, circle: circle };
  marker.on('click', function () { removeHub(hub); });
  state.hubs.push(hub);
  recomputeHubs();
}

function removeHub(hub) {
  hubLayer.removeLayer(hub.marker);
  hubLayer.removeLayer(hub.circle);
  state.hubs = state.hubs.filter(function (h) { return h !== hub; });
  recomputeHubs();
}

function clearHubs() {
  hubLayer.clearLayers();
  state.hubs = [];
  recomputeHubs();
}

function setRadius(km) {
  state.radiusKm = km;
  document.getElementById('radius-out').textContent = km + ' km';
  state.hubs.forEach(function (h) { h.circle.setRadius(km * 1000); });
  recomputeHubs();
}

var CELL_KM2 = 4;   // 2 km grid

function recomputeHubs() {
  var closed = 0, closedScore = 0, totalScore = 0;

  state.gapCells.forEach(function (cell) {
    totalScore += cell.score;
    var covered = state.hubs.some(function (h) {
      return distKm(cell.lat, cell.lon, h.lat, h.lng) <= state.radiusKm;
    });
    if (covered) {
      closed += 1;
      closedScore += cell.score;
      cell.layer.setStyle({ fillColor: '#6b7a5a', color: '#6b7a5a',
                            fillOpacity: 0.35 });
    } else {
      cell.layer.setStyle({ fillColor: gapColour(cell.score),
                            color: gapColour(cell.score), fillOpacity: 0.55 });
    }
  });

  var total = state.gapCells.length;
  var el = document.getElementById('hub-stats');
  if (!total) { el.innerHTML = ''; restStatus(); return; }

  el.innerHTML =
    '<div><span>Hubs placed</span><b>' + state.hubs.length + '</b></div>' +
    '<div><span>Gap cells closed</span><b>' + fmt(closed) + ' / ' + fmt(total) + '</b></div>' +
    '<div><span>Gap area closed</span><b>' + fmt(closed * CELL_KM2) + ' km²</b></div>' +
    '<div><span>By cell count</span><b>' + (100 * closed / total).toFixed(1) + '%</b></div>' +
    '<div><span>By risk score</span><b>' +
      (totalScore ? (100 * closedScore / totalScore).toFixed(1) : '0.0') + '%</b></div>';

  restStatus();
}

/* Greedy set-cover: repeatedly place the hub that closes the most remaining
 * risk score. Candidates are the gap centroids themselves -- a hub is only
 * worth siting where there is gap to close. Cells are bucketed by a coarse
 * lat/lon grid so each candidate only scores its own neighbourhood, which
 * keeps it responsive at 50 km radii over a few thousand cells. */
function suggestHubs(count) {
  if (!state.gapCells.length) { return; }

  var remaining = state.gapCells.filter(function (cell) {
    return !state.hubs.some(function (h) {
      return distKm(cell.lat, cell.lon, h.lat, h.lng) <= state.radiusKm;
    });
  });

  var bucketDeg = state.radiusKm / KM_PER_DEG;
  for (var pick = 0; pick < count && remaining.length; pick++) {
    var buckets = {};
    remaining.forEach(function (cell) {
      var key = Math.floor(cell.lat / bucketDeg) + ':' + Math.floor(cell.lon / bucketDeg);
      (buckets[key] = buckets[key] || []).push(cell);
    });

    var best = null, bestScore = -1;
    remaining.forEach(function (candidate) {
      var bLat = Math.floor(candidate.lat / bucketDeg);
      var bLon = Math.floor(candidate.lon / bucketDeg);
      var score = 0;
      for (var dy = -1; dy <= 1; dy++) {
        for (var dx = -1; dx <= 1; dx++) {
          var near = buckets[(bLat + dy) + ':' + (bLon + dx)];
          if (!near) { continue; }
          for (var i = 0; i < near.length; i++) {
            if (distKm(candidate.lat, candidate.lon, near[i].lat, near[i].lon)
                <= state.radiusKm) {
              score += near[i].score;
            }
          }
        }
      }
      if (score > bestScore) { bestScore = score; best = candidate; }
    });

    if (!best) { break; }
    addHub(L.latLng(best.lat, best.lon));
    remaining = remaining.filter(function (cell) {
      return distKm(cell.lat, cell.lon, best.lat, best.lon) > state.radiusKm;
    });
  }
}

// ------------------------------------------------------------- drone reach

/* The hub radius used to be an arbitrary number of kilometres, unrelated to
 * the response standard the rest of the map argues in. It now comes from
 * data/drone_profiles.json, which derives it from published airframe specs and
 * three limits: time to scene, endurance, and the control link. Under CE rules
 * (which is what the UK follows) the link caps at 8 km, and at a 15 minute
 * standard that is the binding limit -- the airframe could fly further but
 * cannot be commanded further. The slider still overrides, so you can ask
 * "what if BVLOS and a better link", but the default is now defensible. */
var LIMIT_LABEL = {
  time_to_scene: 'time to scene',
  endurance: 'endurance (out, loiter, back)',
  control_link: 'control link — CE 8 km, not the 20 km FCC figure'
};

function modelledRadius() {
  if (!state.drone) { return null; }
  var want = parseFloat(state.band);
  var match = null;
  state.drone.profiles.forEach(function (p) {
    if (Math.abs(p.standard_min - want) < 0.01) { match = p; }
  });
  return match;
}

function applyModelledRadius() {
  var p = modelledRadius();
  var note = document.getElementById('drone-note');
  if (!p) { if (note) { note.textContent = ''; } return; }

  var slider = document.getElementById('radius');
  slider.value = String(p.radius_km);
  setRadius(p.radius_km);

  var a = state.drone.airframe;
  note.innerHTML =
    '<b>' + p.radius_km.toFixed(2) + ' km</b> at a ' + p.standard_min +
    ' min standard, limited by <b>' + LIMIT_LABEL[p.binding_limit] + '</b>. ' +
    'Time to scene ' + p.limits_km.time_to_scene.toFixed(2) + ' km · endurance ' +
    p.limits_km.endurance.toFixed(2) + ' km · link ' +
    p.limits_km.control_link.toFixed(2) + ' km. ' +
    '<span class="hint">' + a.model + ', ' +
    state.drone.endurance.usable_min + ' min usable of ' +
    a.max_flight_time_min + ' min headline</span>';
}

function loadDrone() {
  return getJSON('drone_profiles.json').then(function (payload) {
    state.drone = payload;
    applyModelledRadius();
  }).catch(function () { /* optional */ });
}

// --------------------------------------------------------- response context

/* An isochrone models drive time only. Real arrival also costs call handling
 * and crew turnout, so a "15 minute isochrone" is a longer response than 15
 * minutes -- which means the gap shown here is the optimistic version. Say so
 * rather than letting the map imply otherwise. */
function loadResponseNote() {
  return getJSON('response_times.json').then(function (payload) {
    var england = payload.areas && payload.areas.England;
    var stat = england && england['Secondary Fires'];
    if (!stat) { return; }
    var overhead = stat.call_handling_min + stat.turnout_min;
    document.getElementById('response-note').innerHTML =
      'Isochrones model <b>drive time only</b>. England secondary fires ' +
      '(the wildfire category) also average ' + stat.call_handling_min +
      ' min call handling + ' + stat.turnout_min + ' min turnout, so a ' +
      state.band.replace('min', ' min') + ' band is really about ' +
      (parseFloat(state.band) + overhead).toFixed(1) +
      ' min to arrival. The gap here is the optimistic figure. ' +
      '<span class="hint">FIRE1001 ' + payload.financial_year + '</span>';
  }).catch(function () { /* optional layer */ });
}

// ------------------------------------------------------------------- startup

function init() {
  // doubleClickZoom off: a map click places a drone hub, so a double click
  // would silently drop two of them before zooming. Zoom via wheel or +/-.
  map = L.map('map', { preferCanvas: true, doubleClickZoom: false })
    .setView([53.2, -1.8], 6);
  setBasemap(true);
  hubLayer = L.layerGroup().addTo(map);
  map.on('click', function (event) { addHub(event.latlng); });

  loadStations().then(function (layer) {
    document.getElementById('ly-stations').addEventListener('change', function (e) {
      if (e.target.checked) { layer.addTo(map); } else { map.removeLayer(layer); }
    });
  });

  document.getElementById('ly-gap').addEventListener('change', function (e) {
    var layer = state.gapLayers[state.band];
    if (!layer) { return; }
    if (e.target.checked) { layer.addTo(map); } else { map.removeLayer(layer); }
  });

  document.getElementById('ly-iso').addEventListener('change', function (e) {
    if (e.target.checked) {
      showCoverage(state.band);
    } else if (state.isoLayers[state.band]) {
      map.removeLayer(state.isoLayers[state.band]);
    }
  });

  toggleLayer(document.getElementById('ly-firms'), loadFirms);

  toggleLayer(document.getElementById('ly-builtup'), function () {
    return getJSON('builtup_areas.geojson').then(function (geo) {
      return L.geoJSON(geo, {
        style: { color: '#5a6150', weight: 0.3, fillColor: '#3a4034',
                 fillOpacity: 0.55 },
        interactive: false
      });
    });
  });

  document.getElementById('ly-basemap').addEventListener('change', function (e) {
    setBasemap(e.target.checked);
  });

  document.querySelectorAll('#band-group button').forEach(function (button) {
    button.addEventListener('click', function () {
      showBand(button.dataset.band);
      loadResponseNote();
      applyModelledRadius();
    });
  });

  getJSON('gap_index.json').then(function (index) {
    state.gapIndex = index;
    showBand(state.band);
  }).catch(function () { showBand(state.band); });

  getJSON('wildfire_index.json').then(function (index) {
    state.years = index.years;
    var slider = document.getElementById('year');
    slider.max = String(state.years.length - 1);
    slider.value = String(state.years.length - 1);
    slider.addEventListener('input', function () {
      showYear(Number(slider.value));
    });
    document.getElementById('ly-allyears').addEventListener('change', function (e) {
      showAllYears(e.target.checked);
    });
    showYear(state.years.length - 1);
  }).catch(function () {
    document.getElementById('year-stats').textContent =
      'wildfire_index.json missing — run fetch_wildfire_history.py';
  });

  var radius = document.getElementById('radius');
  radius.addEventListener('input', function () {
    setRadius(Number(radius.value));
    var p = modelledRadius();
    if (p && Math.abs(p.radius_km - Number(radius.value)) > 0.01) {
      document.getElementById('drone-note').innerHTML =
        '<b>Manual override.</b> The modelled reach at a ' + p.standard_min +
        ' min standard is ' + p.radius_km.toFixed(2) + ' km, limited by ' +
        LIMIT_LABEL[p.binding_limit] + '.';
    }
  });

  document.getElementById('suggest').addEventListener('click', function () {
    suggestHubs(5);
  });
  document.getElementById('clear-hubs').addEventListener('click', clearHubs);
  document.getElementById('use-modelled').addEventListener('click', applyModelledRadius);

  loadResponseNote();
  loadDrone();
}

document.addEventListener('DOMContentLoaded', init);
