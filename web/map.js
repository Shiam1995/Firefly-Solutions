/* UK Wildfire Response Gap Map -- browser side.
 *
 * Per CLAUDE.md this renders pre-baked GeoJSON only. The single live
 * computation is drone hub coverage: "is this gap cell centroid within R km of
 * a hub", which is plain radius maths over a few thousand points and needs no
 * network. Nothing here calls a routing or isochrone API.
 *
 * Big layers (built-up areas at 8.6 MB, isochrone bands) are fetched the first
 * time they are switched on rather than up front, so the map is interactive
 * almost immediately.
 */

'use strict';

var DATA = '../data/';
var map, hubLayer, gapLayer, closedLayer;

var state = {
  gapCells: [],     // {lat, lon, score, ha, layer}
  hubs: [],         // {lat, lng, marker, circle}
  radiusKm: 20,
  years: [],
  yearLayers: {},
  activeYear: null,
  isoLayers: {},
  activeBand: 'none',
  builtup: null,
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
    status(fmt(state.gapCells.length) + ' gap cells loaded');
  } else if (state.gapMissing) {
    status('No gap layer yet — run fetch_isochrones.py, then compute_gap_layer.py.', true);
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

function fmt(n) { return n.toLocaleString('en-GB'); }

// ------------------------------------------------------------------- basemap

var basemap = null;
function setBasemap(on) {
  if (on && !basemap) {
    basemap = L.tileLayer(
      'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      { maxZoom: 17, attribution: '&copy; OpenStreetMap contributors',
        className: 'basemap-tiles' });
    basemap.addTo(map);
  } else if (!on && basemap) {
    map.removeLayer(basemap);
    basemap = null;
  }
}

// -------------------------------------------------------------------- layers

function gapColour(score) {
  // Sequential ramp, dark to hot, so high-score cells read first.
  if (score >= 0.85) { return '#c1121f'; }
  if (score >= 0.65) { return '#e8412c'; }
  if (score >= 0.45) { return '#f77f3f'; }
  if (score >= 0.25) { return '#f4b860'; }
  return '#d9cba3';
}

function loadGap() {
  return getJSON('gap_layer.geojson').then(function (geo) {
    gapLayer = L.geoJSON(geo, {
      style: function (f) {
        return { color: gapColour(f.properties.score), weight: 0.4,
                 fillOpacity: 0.55, fillColor: gapColour(f.properties.score) };
      },
      onEachFeature: function (f, layer) {
        var p = f.properties;
        layer.bindPopup(
          '<b>Gap cell ' + p.cell_id + '</b><br>' +
          'score ' + p.score.toFixed(2) + '<br>' +
          p.years_burned + ' distinct years burned nearby<br>' +
          fmt(Math.round(p.burned_ha)) + ' ha burned within 2 km');
        state.gapCells.push({
          lat: p.centroid_lat, lon: p.centroid_lon,
          score: p.score, ha: p.burned_ha, layer: layer
        });
      }
    });
    gapLayer.addTo(map);
    document.getElementById('n-gap').textContent = fmt(state.gapCells.length);
    recomputeHubs();
    return geo;
  }).catch(function () {
    document.getElementById('n-gap').textContent = 'missing';
    state.gapMissing = true;
    restStatus();
  });
}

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

function toggleLayer(checkbox, layerGetter) {
  var layer = null;
  checkbox.addEventListener('change', function () {
    if (checkbox.checked) {
      Promise.resolve(layer || layerGetter()).then(function (l) {
        layer = l;
        if (l && checkbox.checked) { l.addTo(map); }
      });
    } else if (layer) {
      map.removeLayer(layer);
    }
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
    fmt(entry.fires) + ' fires, ' + fmt(Math.round(entry.area_ha)) + ' ha burned' +
    (entry.crosscheck ? '  (brief cites ' + entry.crosscheck.brief_fires +
      ' / ' + fmt(entry.crosscheck.brief_area_ha) + ' ha)' : '');

  if (document.getElementById('ly-allyears').checked) { return; }

  Object.keys(state.yearLayers).forEach(function (y) {
    if (Number(y) !== entry.year && map.hasLayer(state.yearLayers[y])) {
      map.removeLayer(state.yearLayers[y]);
    }
  });

  if (state.yearLayers[entry.year]) {
    state.yearLayers[entry.year].addTo(map);
    return;
  }
  getJSON(entry.file).then(function (geo) {
    var layer = L.geoJSON(geo, {
      style: styleFire,
      onEachFeature: function (f, lyr) {
        lyr.bindPopup('<b>' + Math.round(f.properties.area_ha) + ' ha</b><br>' +
                      f.properties.start);
      }
    });
    state.yearLayers[entry.year] = layer;
    if (state.activeYear === entry.year) { layer.addTo(map); }
  });
  state.activeYear = entry.year;
}

function showAllYears(on) {
  if (!on) {
    Object.keys(state.yearLayers).forEach(function (y) {
      if (map.hasLayer(state.yearLayers[y])) { map.removeLayer(state.yearLayers[y]); }
    });
    showYear(document.getElementById('year').value);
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

// --------------------------------------------------------------- isochrones

function setBand(band) {
  Object.keys(state.isoLayers).forEach(function (b) {
    if (b !== band && map.hasLayer(state.isoLayers[b])) {
      map.removeLayer(state.isoLayers[b]);
    }
  });
  state.activeBand = band;
  var note = document.getElementById('iso-note');
  if (band === 'none') { note.textContent = ''; return; }

  if (state.isoLayers[band]) {
    state.isoLayers[band].addTo(map);
    note.textContent = 'Reachable within ' + band.replace('min', ' minutes') + ' by road.';
    return;
  }
  getJSON('isochrones_' + band + '.geojson').then(function (geo) {
    var layer = L.geoJSON(geo, {
      style: { color: '#4a9d7f', weight: 1, fillColor: '#4a9d7f', fillOpacity: 0.18 }
    });
    state.isoLayers[band] = layer;
    if (state.activeBand === band) { layer.addTo(map); }
    note.textContent = 'Reachable within ' + band.replace('min', ' minutes') + ' by road.';
  }).catch(function () {
    note.textContent = 'Band not built yet — run fetch_isochrones.py (needs ORS_API_KEY).';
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
  state.hubs.forEach(function (h) { h.circle.setRadius(km * 1000); });
  recomputeHubs();
}

/* The live recalculation. A cell is closed when its centroid falls inside any
 * hub radius. Cell area is constant (2 km grid = 4 km2), so closed area is
 * just a count. */
var CELL_KM2 = 4;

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
      cell.layer.setStyle({ fillColor: '#6b7a5a', color: '#6b7a5a', fillOpacity: 0.35 });
    } else {
      cell.layer.setStyle({ fillColor: gapColour(cell.score),
                            color: gapColour(cell.score), fillOpacity: 0.55 });
    }
  });

  var total = state.gapCells.length;
  var el = document.getElementById('hub-stats');
  if (!total) { el.innerHTML = ''; return; }

  var pct = total ? (100 * closed / total) : 0;
  var pctScore = totalScore ? (100 * closedScore / totalScore) : 0;
  el.innerHTML =
    '<div><span>Hubs placed</span><b>' + state.hubs.length + '</b></div>' +
    '<div><span>Gap cells closed</span><b>' + fmt(closed) + ' / ' + fmt(total) + '</b></div>' +
    '<div><span>Gap area closed</span><b>' + fmt(closed * CELL_KM2) + ' km²</b></div>' +
    '<div><span>By cell count</span><b>' + pct.toFixed(1) + '%</b></div>' +
    '<div><span>By risk score</span><b>' + pctScore.toFixed(1) + '%</b></div>';

  restStatus();
}

/* Greedy set-cover: repeatedly place the hub that closes the most remaining
 * risk score. Candidates are the gap centroids themselves -- a hub is only
 * worth siting where there is gap to close.
 *
 * Naive O(candidates x cells) per pick. At a few thousand cells that is a few
 * million ops per hub, which is milliseconds, so the cells are bucketed by a
 * coarse lat/lon grid to skip obviously-distant pairs and keep it snappy even
 * at 50 km radii. */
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

  loadGap().then(function () {
    document.getElementById('ly-gap').addEventListener('change', function (e) {
      if (e.target.checked) { gapLayer.addTo(map); } else { map.removeLayer(gapLayer); }
    });
  });

  toggleLayer(document.getElementById('ly-builtup'), function () {
    return getJSON('builtup_areas.geojson').then(function (geo) {
      return L.geoJSON(geo, {
        style: { color: '#5a6150', weight: 0.3, fillColor: '#3a4034', fillOpacity: 0.55 },
        interactive: false
      });
    });
  });

  document.getElementById('ly-basemap').addEventListener('change', function (e) {
    setBasemap(e.target.checked);
  });

  document.querySelectorAll('#band-group button').forEach(function (button) {
    button.addEventListener('click', function () {
      document.querySelectorAll('#band-group button').forEach(function (b) {
        b.classList.toggle('on', b === button);
      });
      setBand(button.dataset.band);
    });
  });

  getJSON('wildfire_index.json').then(function (index) {
    state.years = index.years;
    var slider = document.getElementById('year');
    slider.max = String(state.years.length - 1);
    slider.value = String(state.years.length - 1);
    slider.addEventListener('input', function () { showYear(Number(slider.value)); });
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
    document.getElementById('radius-out').textContent = radius.value + ' km';
    setRadius(Number(radius.value));
  });

  document.getElementById('suggest').addEventListener('click', function () {
    suggestHubs(5);
  });
  document.getElementById('clear-hubs').addEventListener('click', clearHubs);
}

document.addEventListener('DOMContentLoaded', init);
