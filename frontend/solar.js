// ── Map state ──────────────────────────────────────────────────────
let map;
let currentPolygon = null, drawMode = false;
let vertices = [], vertexMarkers = [];
let currentMapId = null, pollInterval = null;
let currentAnalysisId = null, analysisPoll = null;
let currentBasemap = 'satellite';
let layoutVisible = false;
let _lytMarkers = [];
let _lytAnimId  = null;
// "Tahmini kapasite" = centroid mw_per_ha × heatmap alanı (ha). İki kaynak
// (heatmap stats + centroid analizi) farklı zamanlarda gelir; ikisi de
// gelince hesaplanır.
let lastAreaKm2 = null, lastMwPerHa = null;

const BASEMAPS = {
  satellite: {
    version: 8,
    sources: {
      esri: {
        type: 'raster',
        tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
        tileSize: 256,
        attribution: '© Esri, Maxar, Earthstar Geographics'
      },
      labels: {
        type: 'raster',
        tiles: ['https://basemaps.cartocdn.com/dark_only_labels/{z}/{x}/{y}.png'],
        tileSize: 256,
      }
    },
    layers: [
      { id: 'esri', type: 'raster', source: 'esri' },
      { id: 'labels', type: 'raster', source: 'labels', paint: { 'raster-opacity': 0.75 } },
    ],
  },
  dark: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
  topo: {
    version: 8,
    sources: {
      osm: {
        type: 'raster',
        tiles: ['https://a.tile.opentopomap.org/{z}/{x}/{y}.png'],
        tileSize: 256,
        attribution: '© OpenTopoMap'
      },
    },
    layers: [{ id: 'osm', type: 'raster', source: 'osm' }],
  },
};

function initMap() {
  map = new maplibregl.Map({
    container: 'map',
    style: BASEMAPS.satellite,
    center: [35.0, 39.0],
    zoom: 5,
    transformRequest: (url, resourceType) => {
      if (resourceType === 'Tile' && url.includes('/api/v1/maps/')) {
        return { url, headers: { 'Authorization': `Bearer ${authToken}` } };
      }
    },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');
  map.on('click', onMapClick);
  map.on('dblclick', onMapDblClick);
  map.on('contextmenu', onMapDblClick);
  map.on('moveend', refreshGridSubs);
  map.on('moveend', refreshConstraintMask);
  map.on('load', setupGridLayer);
  map.on('load', setupConstraintMask);
}

function changeBasemap(name) {
  currentBasemap = name;
  // Re-create map fully — simpler than swapping styles with overlays
  const center = map.getCenter();
  const zoom = map.getZoom();
  const hadHeatmap = currentMapId && map.getLayer('heatmap-layer');
  map.remove();
  map = new maplibregl.Map({
    container: 'map',
    style: BASEMAPS[name],
    center: [center.lng, center.lat],
    zoom,
    transformRequest: (url, resourceType) => {
      if (resourceType === 'Tile' && url.includes('/api/v1/maps/')) {
        return { url, headers: { 'Authorization': `Bearer ${authToken}` } };
      }
    },
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');
  map.on('click', onMapClick);
  map.on('dblclick', onMapDblClick);
  map.on('contextmenu', onMapDblClick);
  map.on('moveend', refreshGridSubs);
  map.on('moveend', refreshConstraintMask);
  map.on('load', () => {
    if (currentPolygon) drawPolygonOnMap(currentPolygon);
    if (hadHeatmap) loadHeatmap(currentMapId);
    _gridLastKey = '';
    setupGridLayer();
    _cmaskLastKey = '';
    setupConstraintMask();
  });
}

// ── Polygon draw ───────────────────────────────────────────────────
function toggleDraw() {
  drawMode = !drawMode;
  const btn = document.getElementById('draw-btn');
  const hint = document.getElementById('draw-hint');
  if (drawMode) {
    clearPolygon();
    btn.classList.add('active');
    btn.textContent = '✏ Çizim Modu Aktif';
    hint.style.display = 'block';
    map.getCanvas().style.cursor = 'crosshair';
    // Çift tık polygon'u kapatır — harita zoom yapmasın
    map.doubleClickZoom.disable();
  } else {
    btn.classList.remove('active');
    btn.textContent = '✏ Polygon Çiz';
    hint.style.display = 'none';
    map.getCanvas().style.cursor = '';
    map.doubleClickZoom.enable();
  }
}

function onMapClick(e) {
  if (!drawMode) return;
  e.preventDefault();
  const { lng, lat } = e.lngLat;
  const why = _cmaskReasonAt(lng, lat);
  if (why) { _cmaskToast('🚫 Bu nokta yasak bölgede: ' + why); return; }
  vertices.push([lng, lat]);
  const el = document.createElement('div');
  el.className = 'vertex-marker';
  const m = new maplibregl.Marker({ element: el }).setLngLat([lng, lat]).addTo(map);
  vertexMarkers.push(m);
  updateVertexCount();
  if (vertices.length >= 3) drawPreview();
}

function onMapDblClick(e) {
  if (!drawMode || vertices.length < 3) return;
  e.preventDefault();
  finishPolygon();
}

function finishPolygon() {
  if (vertices.length < 3) return;
  const ring = [...vertices, vertices[0]];
  currentPolygon = { type: 'Polygon', coordinates: [ring] };
  drawMode = false;
  const btn = document.getElementById('draw-btn');
  btn.classList.remove('active');
  btn.textContent = '✏ Polygon Çiz';
  document.getElementById('draw-hint').style.display = 'none';
  map.getCanvas().style.cursor = '';
  map.doubleClickZoom.enable();
  drawPreview(true);
  document.getElementById('clear-btn').style.display = 'block';
  showPolygonArea(polygonAreaHa(currentPolygon) / 100);

  const why = _cmaskPolygonHit(currentPolygon);
  if (why) { _markPolygonBlocked(why); return; }   // analiz kilitli kalır

  document.getElementById('analyse-btn').disabled = false;
  setLayoutBtn('locked');
  updateGridCable();   // seçilen alan → en yakın trafoya ⚡ kablo önizleme
}

function drawPreview(final = false) {
  if (map.getLayer('polygon-fill'))    map.removeLayer('polygon-fill');
  if (map.getLayer('polygon-outline')) map.removeLayer('polygon-outline');
  if (map.getSource('polygon'))        map.removeSource('polygon');
  if (vertices.length < 3) return;
  const ring = [...vertices, vertices[0]];
  drawPolygonOnMap({ type: 'Polygon', coordinates: [ring] }, final);
}

function drawPolygonOnMap(geom, final = true) {
  if (map.getLayer('polygon-fill'))    map.removeLayer('polygon-fill');
  if (map.getLayer('polygon-outline')) map.removeLayer('polygon-outline');
  if (map.getSource('polygon'))        map.removeSource('polygon');
  map.addSource('polygon', { type: 'geojson', data: { type: 'Feature', geometry: geom } });
  map.addLayer({
    id: 'polygon-fill', type: 'fill', source: 'polygon',
    paint: { 'fill-color': '#14a085', 'fill-opacity': final ? 0.15 : 0.08 },
  });
  map.addLayer({
    id: 'polygon-outline', type: 'line', source: 'polygon',
    paint: { 'line-color': '#1ec6a3', 'line-width': 2, 'line-dasharray': final ? [1] : [3, 2] },
  });
}

function updateVertexCount() {
  const el = document.getElementById('vertex-count');
  if (vertices.length > 0) { el.style.display = 'block'; el.textContent = `${vertices.length} köşe`; }
}

function clearPolygon() {
  vertices = [];
  vertexMarkers.forEach(m => m.remove());
  vertexMarkers = [];
  currentPolygon = null;
  if (map.getLayer('polygon-fill'))    map.removeLayer('polygon-fill');
  if (map.getLayer('polygon-outline')) map.removeLayer('polygon-outline');
  if (map.getSource('polygon'))        map.removeSource('polygon');
  removeHeatmap();
  removeLayoutLayers();
  clearGridCable();
  document.getElementById('clear-btn').style.display = 'none';
  document.getElementById('vertex-count').style.display = 'none';
  document.getElementById('analyse-btn').disabled = true;
  document.getElementById('legend').style.display = 'none';
  setLayoutBtn('hidden');
  resetRightPanel();
  const _ct = document.getElementById('cmask-toast');
  if (_ct) _ct.style.display = 'none';
  setStatus('');
}

function resetRightPanel() {
  document.getElementById('right-empty').style.display = 'flex';
  document.getElementById('right-content').style.display = 'none';
  document.getElementById('pdf-btn').disabled = true;
  document.getElementById('layout-section').style.display = 'none';
  lastAreaKm2 = null;
  lastMwPerHa = null;
}

// ── Boundary search ────────────────────────────────────────────────
async function searchBoundary() {
  const q = document.getElementById('boundary-q').value.trim();
  if (!q) return;
  const list = document.getElementById('boundary-list');
  list.innerHTML = '<div style="color:var(--text-dim);font-size:12px;padding:6px">Aranıyor…</div>';
  try {
    const r = await apiFetch(`/api/v1/boundaries/search?q=${encodeURIComponent(q)}`);
    if (!r.ok) { list.innerHTML = '<div style="color:var(--danger);font-size:12px;padding:6px">Bulunamadı.</div>'; return; }
    const results = await r.json();
    if (!results.length) { list.innerHTML = '<div style="color:var(--text-faint);font-size:12px;padding:6px">Sonuç yok.</div>'; return; }
    list.innerHTML = '';
    results.forEach(b => {
      const div = document.createElement('div');
      div.className = 'boundary-item';
      div.innerHTML = `<div class="b-name">${b.name.split(',')[0]}</div><div class="b-area">~${b.area_km2.toLocaleString()} km²</div>`;
      div.onclick = () => selectBoundary(b);
      list.appendChild(div);
    });
  } catch {
    list.innerHTML = '<div style="color:var(--danger);font-size:12px;padding:6px">Bağlantı hatası.</div>';
  }
}

function selectBoundary(b) {
  clearPolygon();
  currentPolygon = b.geojson;
  drawPolygonOnMap(b.geojson, true);
  const [w, s, e, n] = b.bounds;
  map.fitBounds([[w, s], [e, n]], { padding: 60 });
  document.getElementById('clear-btn').style.display = 'block';
  document.getElementById('analyse-btn').disabled = false;
  document.getElementById('boundary-list').innerHTML = '';
  showPolygonArea(b.area_km2);
  setLayoutBtn('locked');
  // Sınır arama: yeni görünüm + maske yüklenince ertelenmiş doğrulama
  // (fitBounds sırasında anlık queryRenderedFeatures güvenilmez).
  // Backend legal.py (skor 0) yine kesin guard.
  setTimeout(() => {
    const why = _cmaskPolygonHit(currentPolygon);
    if (why) _markPolygonBlocked(why);
  }, 1400);
}

// ── Analysis ───────────────────────────────────────────────────────
async function startAnalysis() {
  if (!currentPolygon) return;
  if (!isAuthed()) { openAuthModal('login'); return; }

  if (pollInterval)   { clearInterval(pollInterval); pollInterval = null; }
  if (analysisPoll)   { clearInterval(analysisPoll); analysisPoll = null; }

  removeHeatmap();
  resetRightPanel();
  setStatus('pending', '⏳ Analiz kuyruğa alındı…');
  document.getElementById('analyse-btn').disabled = true;

  const params = collectParams();

  // Kick off heatmap job
  const mapBody = {
    geom: currentPolygon,
    resolution_m: params.resolution,
    panel_tech:   params.panel_tech,
    tracking:     params.tracking,
    country_code: params.country_code,
    name:         document.getElementById('boundary-q').value || 'Manuel Çizim',
  };

  try {
    const r = await apiFetch('/api/v1/maps', { method: 'POST', body: JSON.stringify(mapBody) });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      if (r.status === 402) {
        setStatus('failed', '✕ Yetersiz kredi. Hesabını yükle.');
      } else {
        setStatus('failed', '✕ Hata: ' + (err.detail || r.statusText));
      }
      document.getElementById('analyse-btn').disabled = false;
      return;
    }
    const job = await r.json();
    currentMapId = job.id;
    setStatus('running', '⚙ Heatmap raster üretiliyor…');
    pollInterval = setInterval(pollMapJob, 3000);

    // Balance refresh (cost charged)
    updateAuthUi();
  } catch {
    setStatus('failed', '✕ Sunucuya bağlanılamadı.');
    document.getElementById('analyse-btn').disabled = false;
    return;
  }

  // In parallel: centroid point analysis for right-panel breakdown
  startCentroidAnalysis(params);
}

function collectParams() {
  return {
    resolution: parseInt(document.getElementById('resolution').value),
    panel_tech: document.getElementById('panel-tech').value,
    tracking:   document.getElementById('tracking').value,
    country_code: document.getElementById('country-code').value.toUpperCase() || 'DEFAULT',
  };
}

async function startCentroidAnalysis(params) {
  const c = polygonCentroid(currentPolygon);
  if (!c) return;
  const body = {
    lat: c.lat, lon: c.lon,
    area_ha: polygonAreaHa(currentPolygon),
    panel_tech: params.panel_tech,
    tracking: params.tracking,
    country_code: params.country_code,
  };
  try {
    const r = await apiFetch('/api/v1/analyses', { method: 'POST', body: JSON.stringify(body) });
    if (!r.ok) return; // optional, fail silently
    const job = await r.json();
    currentAnalysisId = job.id;
    analysisPoll = setInterval(pollAnalysisJob, 3000);
  } catch { /* optional */ }
}

function polygonAreaHa(geom) {
  if (!geom || !geom.coordinates) return 100;
  const ring = geom.coordinates[0];
  if (!ring || ring.length < 4) return 100;
  const n = ring.length - 1;
  // Ortalama enlem ile cos(lat) düzeltmesi — shoelace km²
  const latRad = ring.slice(0, n).reduce((s, p) => s + p[1], 0) / n * Math.PI / 180;
  const kx = Math.cos(latRad) * 111.32;  // derece lon → km
  const ky = 110.54;                      // derece lat → km
  let area = 0;
  for (let i = 0; i < n; i++) {
    const j = (i + 1) % n;
    area += (ring[i][0] * kx) * (ring[j][1] * ky) - (ring[j][0] * kx) * (ring[i][1] * ky);
  }
  const km2 = Math.abs(area) / 2;
  return Math.min(Math.max(km2 * 100, 1), 50000);  // ha, clamp [1, 50000]
}

function polygonCentroid(geom) {
  if (!geom || !geom.coordinates) return null;
  const ring = geom.coordinates[0];
  if (!ring || ring.length < 3) return null;
  let sx = 0, sy = 0, n = 0;
  for (let i = 0; i < ring.length - 1; i++) {
    sx += ring[i][0]; sy += ring[i][1]; n++;
  }
  return { lon: sx / n, lat: sy / n };
}

async function pollMapJob() {
  if (!currentMapId) return;
  try {
    const r = await apiFetch(`/api/v1/maps/${currentMapId}`);
    const job = await r.json();
    if (job.status === 'running') setStatus('running', '⚙ Heatmap raster üretiliyor…');
    if (job.status === 'pending') setStatus('pending', '⏳ Kuyrukta bekliyor…');
    if (job.status === 'done') {
      clearInterval(pollInterval); pollInterval = null;
      setStatus('done', '✔ Harita hazır');
      showStats(job.stats);
      loadHeatmap(currentMapId);
      document.getElementById('analyse-btn').disabled = false;
      document.getElementById('legend').style.display = 'block';
      setLayoutBtn('ready');
    }
    if (job.status === 'failed') {
      clearInterval(pollInterval); pollInterval = null;
      setStatus('failed', '✕ Hata: ' + (job.error || 'bilinmiyor'));
      document.getElementById('analyse-btn').disabled = false;
    }
  } catch { /* transient */ }
}

async function pollAnalysisJob() {
  if (!currentAnalysisId) return;
  try {
    const r = await apiFetch(`/api/v1/analyses/${currentAnalysisId}`);
    const job = await r.json();
    if (job.status === 'done') {
      clearInterval(analysisPoll); analysisPoll = null;
      renderBreakdown(job.result || job);
      document.getElementById('pdf-btn').disabled = false;
    }
    if (job.status === 'failed') {
      clearInterval(analysisPoll); analysisPoll = null;
    }
  } catch { /* transient */ }
}

// ── Heatmap layer ──────────────────────────────────────────────────
function loadHeatmap(mapId) {
  removeHeatmap();
  const tileUrl = `/api/v1/maps/${mapId}/tiles/{z}/{x}/{y}.png`;
  map.addSource('heatmap', { type: 'raster', tiles: [tileUrl], tileSize: 256, minzoom: 5, maxzoom: 16 });
  const before = map.getLayer('polygon-fill') ? 'polygon-fill' : undefined;
  map.addLayer({ id: 'heatmap-layer', type: 'raster', source: 'heatmap', paint: { 'raster-opacity': 0.70 } }, before);
  loadConstraints(mapId);
}

function removeHeatmap() {
  for (const id of ['constraint-labels','constraint-icons','constraint-count','constraint-clusters'])
    if (map.getLayer(id)) map.removeLayer(id);
  if (map.getSource('constraints'))  map.removeSource('constraints');
  if (map.getLayer('heatmap-layer')) map.removeLayer('heatmap-layer');
  if (map.getSource('heatmap'))      map.removeSource('heatmap');
  removeLayoutLayers();
}

async function loadConstraints(mapId) {
  try {
    const r = await apiFetch(`/api/v1/maps/${mapId}/constraints`);
    if (!r.ok) return;
    const geojson = await r.json();
    if (!geojson.features || !geojson.features.length) return;

    map.addSource('constraints', { type: 'geojson', data: geojson, cluster: true, clusterMaxZoom: 13, clusterRadius: 48 });
    map.addLayer({
      id: 'constraint-clusters', type: 'circle', source: 'constraints',
      filter: ['has', 'point_count'],
      paint: {
        'circle-color': '#e53935',
        'circle-radius': ['step', ['get', 'point_count'], 14, 20, 18, 100, 22],
        'circle-stroke-width': 2, 'circle-stroke-color': '#fff', 'circle-opacity': 0.85,
      },
    });
    map.addLayer({
      id: 'constraint-count', type: 'symbol', source: 'constraints',
      filter: ['has', 'point_count'],
      layout: { 'text-field': ['get', 'point_count_abbreviated'], 'text-size': 12, 'text-allow-overlap': true, 'text-ignore-placement': true },
      paint: { 'text-color': '#fff' },
    });
    map.addLayer({
      id: 'constraint-icons', type: 'circle', source: 'constraints',
      filter: ['!', ['has', 'point_count']],
      paint: {
        'circle-color': ['case', ['==', ['get', 'block_type'], 'hard'], '#e53935', '#f57c00'],
        'circle-radius': 9, 'circle-stroke-width': 2, 'circle-stroke-color': '#fff', 'circle-opacity': 0.9,
      },
    });
    map.addLayer({
      id: 'constraint-labels', type: 'symbol', source: 'constraints',
      filter: ['!', ['has', 'point_count']],
      layout: { 'text-field': '!', 'text-size': 14, 'text-allow-overlap': true, 'text-ignore-placement': true },
      paint: { 'text-color': '#fff' },
    });

    map.on('click', 'constraint-clusters', (e) => {
      const src = map.getSource('constraints');
      const cid = e.features[0].properties.cluster_id;
      src.getClusterExpansionZoom(cid, (err, zoom) => {
        if (!err) map.easeTo({ center: e.features[0].geometry.coordinates, zoom });
      });
    });
    map.on('click', 'constraint-icons', (e) => {
      const p = e.features[0].properties;
      const isHard = p.block_type === 'hard';
      const color = isHard ? '#e53935' : '#f57c00';
      const label = isHard ? '🚫 YASAKLI ALAN' : '⚠ İZNE TABİ ALAN';
      new maplibregl.Popup({ maxWidth: '300px' })
        .setLngLat(e.lngLat)
        .setHTML(`<div style="font-family:system-ui;font-size:13px;line-height:1.7">
          <b style="color:${color};font-size:14px;display:block;margin-bottom:4px">${label}</b>
          ${p.reason || 'Kısıtlı alan'}
        </div>`)
        .addTo(map);
    });
    for (const id of ['constraint-clusters','constraint-icons','constraint-labels']) {
      map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
      map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
    }
  } catch(err) { console.warn('Constraint layer error:', err); }
}

function updateOpacity(v) {
  document.getElementById('opacity-val').textContent = v + '%';
  if (map.getLayer('heatmap-layer'))
    map.setPaintProperty('heatmap-layer', 'raster-opacity', v / 100);
}

// ── Right panel render ─────────────────────────────────────────────
function showPolygonArea(areaKm2) {
  document.getElementById('right-empty').style.display = 'none';
  document.getElementById('right-content').style.display = 'block';
  document.getElementById('kv-area').textContent = areaKm2.toFixed(1) + ' km²';
  lastAreaKm2 = areaKm2;
  refreshCapacityEstimate();
}

function showStats(stats) {
  if (!stats) return;
  document.getElementById('right-empty').style.display = 'none';
  document.getElementById('right-content').style.display = 'block';
  document.getElementById('score-mean-big').textContent = stats.score_mean.toFixed(1);
  document.getElementById('score-min').textContent      = stats.score_min.toFixed(1);
  document.getElementById('score-max').textContent      = stats.score_max.toFixed(1);

  if (stats.area_km2) {
    document.getElementById('kv-area').textContent = stats.area_km2.toFixed(1) + ' km²';
    lastAreaKm2 = stats.area_km2;
    refreshCapacityEstimate();
  }
  if (stats.pixel_count) {
    document.getElementById('kv-points').textContent = stats.pixel_count.toLocaleString();
  }
}

// Kapasite = mw_per_ha (centroid analizi) × alan (heatmap stats, ha).
// Skorla ölçeklenmez — skor bir derate faktörü değil.
function refreshCapacityEstimate() {
  if (lastAreaKm2 == null || lastMwPerHa == null) return;
  const capMW = lastMwPerHa * lastAreaKm2 * 100;  // 1 km² = 100 ha
  document.getElementById('kv-capacity').textContent =
    '~' + capMW.toLocaleString(undefined, { maximumFractionDigits: 0 }) + ' MW';
}

const CRITERIA_LABELS = {
  ghi: 'GHI', solar: 'GHI',
  sebeke: 'Grid', grid: 'Grid',
  egim: 'Slope', slope: 'Slope',
  yasal: 'Legal', legal: 'Legal',
  baki: 'Aspect', aspect: 'Aspect',
  golge: 'Shade', shade: 'Shade',
  arazi: 'Land', land_cover: 'Land',
  erisim: 'Access', access: 'Access',
};

function renderBreakdown(result) {
  if (!result) return;
  // API şeması: AnalysisResult.breakdown = { egim:{value,unit,score,weight}, ... }
  const breakdown = result.breakdown || {};
  const container = document.getElementById('criteria-bars');
  container.innerHTML = '';

  Object.entries(breakdown).forEach(([key, val]) => {
    if (!val || typeof val.score !== 'number') return;
    const label = CRITERIA_LABELS[key.toLowerCase()] || key;
    const pct = Math.max(0, Math.min(100, val.score));
    const cls = pct < 40 ? 'low' : pct < 65 ? 'mid' : '';
    const el = document.createElement('div');
    el.className = 'criterion';
    el.innerHTML = `
      <span class="c-name">${label}</span>
      <div class="c-bar"><div class="c-fill ${cls}" style="width:${pct}%"></div></div>
      <span class="c-val">${pct.toFixed(0)}</span>
    `;
    container.appendChild(el);
  });

  // Capacity / financial — şemada capacity.mw_per_ha (top-level değil)
  const mwha = result.capacity && result.capacity.mw_per_ha;
  if (typeof mwha === 'number') {
    document.getElementById('fin-mwha').textContent = mwha.toFixed(3);
    lastMwPerHa = mwha;
    refreshCapacityEstimate();
  }
  const fin = result.financial || {};
  if (fin.total_investment_usd) document.getElementById('fin-capex').textContent = '$' + (fin.total_investment_usd/1e6).toFixed(1) + 'M';
  if (result.irr_estimate !== undefined) document.getElementById('fin-irr').textContent = result.irr_estimate.toFixed(1) + '%';
  if (fin.payback_years !== undefined) {
    const p = fin.payback_years;
    document.getElementById('fin-payback').textContent = p >= 999 ? '—' : p.toFixed(1) + ' yr';
  }

  if (result.narrative) {
    document.getElementById('narrative-section').style.display = 'block';
    document.getElementById('narrative-text').textContent = result.narrative;
  }
}

async function downloadPdf() {
  if (!currentAnalysisId) return;
  try {
    const r = await apiFetch(`/api/v1/analyses/${currentAnalysisId}/report`);
    if (!r.ok) return;
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `GeoHan_${currentAnalysisId}.pdf`;
    a.click(); URL.revokeObjectURL(url);
  } catch {}
}

// ── Layout katmanı ─────────────────────────────────────────────────
const _LYT_LAYERS = [
  'lyt-buildable', 'lyt-setback', 'lyt-blocks-fill', 'lyt-blocks-line',
  'lyt-roads', 'lyt-interconnect-bg', 'lyt-access',
  'lyt-osm-lines', 'lyt-osm-subs',
];
const _LYT_SOURCES = ['lyt-src'];

function _clearLayoutAnim() {
  if (_lytAnimId) { cancelAnimationFrame(_lytAnimId); _lytAnimId = null; }
  if (typeof _simClearAll === 'function') _simClearAll();
  for (const m of _lytMarkers) m.remove();
  _lytMarkers = [];
}

function _lytMarker(cls, lngLat, title) {
  const el = Object.assign(document.createElement('div'), { className: cls });
  if (title) el.title = title;
  const m = new maplibregl.Marker({ element: el, anchor: 'center' }).setLngLat(lngLat).addTo(map);
  _lytMarkers.push(m);
  return m;
}

function _startFlowAnim(coords) {
  if (!coords || coords.length < 2) return;
  const cum = [0];
  for (let i = 1; i < coords.length; i++) {
    const dx = coords[i][0] - coords[i-1][0], dy = coords[i][1] - coords[i-1][1];
    cum.push(cum[i-1] + Math.sqrt(dx*dx + dy*dy));
  }
  const total = cum[cum.length - 1];
  if (total < 1e-10) return;

  function ptAt(d) {
    d = ((d % total) + total) % total;
    for (let i = 1; i < cum.length; i++) {
      if (d <= cum[i]) {
        const t = (d - cum[i-1]) / (cum[i] - cum[i-1]);
        return [coords[i-1][0] + t*(coords[i][0]-coords[i-1][0]),
                coords[i-1][1] + t*(coords[i][1]-coords[i-1][1])];
      }
    }
    return coords[coords.length - 1];
  }

  const N = 4, PERIOD = 2.5;
  const dots = Array.from({ length: N }, () => {
    const el = Object.assign(document.createElement('div'), { className: 'lyt-marker-flow' });
    const m = new maplibregl.Marker({ element: el, anchor: 'center' }).setLngLat(coords[0]).addTo(map);
    _lytMarkers.push(m);
    return m;
  });

  let t0 = null;
  function frame(ts) {
    if (!t0) t0 = ts;
    const elapsed = (ts - t0) / 1000;
    const traveled = (elapsed % PERIOD) / PERIOD * total;
    for (let i = 0; i < N; i++)
      dots[i].setLngLat(ptAt(traveled + (i / N) * total));
    if (map.getLayer('lyt-blocks-fill'))
      map.setPaintProperty('lyt-blocks-fill', 'fill-opacity', 0.50 + 0.09 * Math.sin(elapsed * 1.8));
    _lytAnimId = requestAnimationFrame(frame);
  }
  _lytAnimId = requestAnimationFrame(frame);
}

function removeLayoutLayers() {
  _clearLayoutAnim();
  if (typeof _simClearAll === 'function') _simClearAll();
  for (const id of _LYT_LAYERS) if (map.getLayer(id)) map.removeLayer(id);
  for (const id of _LYT_SOURCES) if (map.getSource(id)) map.removeSource(id);
  layoutVisible = false;
  const _b = document.getElementById('layout-btn');
  _b.classList.remove('active');
  if (!_b.disabled) _b.textContent = '⚡ Santral Simülasyonu';
  document.getElementById('layout-legend').style.display = 'none';
  document.getElementById('layout-section').style.display = 'none';
  document.getElementById('lyt-elec').style.display = 'none';
  document.getElementById('lyt-sld').innerHTML = '';
  if (typeof updateGridCable === 'function') updateGridCable();
}

// Buton durumu: 'hidden' (poligon yok) | 'locked' (poligon var, ısı haritası yok)
// | 'ready' (premium ısı haritası tamam → simülasyon çalışır)
function setLayoutBtn(state) {
  const btn = document.getElementById('layout-btn');
  if (state === 'hidden') { btn.style.display = 'none'; return; }
  btn.style.display = 'block';
  if (state === 'ready') {
    btn.disabled = false;
    btn.title = 'Santral mühendislik simülasyonunu göster';
    if (!layoutVisible) btn.textContent = '⚡ Santral Simülasyonu';
  } else { // locked
    btn.disabled = true;
    btn.title = 'Premium ısı haritası tamamlanınca açılır — simülasyon ona dayanır';
    btn.textContent = '⚡ Santral Simülasyonu (kilitli)';
  }
}

async function toggleLayout() {
  if (!currentMapId) return;
  if (layoutVisible) { removeLayoutLayers(); return; }
  const btn = document.getElementById('layout-btn');
  btn.disabled = true;
  btn.textContent = '⚡ Yükleniyor…';
  try {
    const r = await apiFetch(`/api/v1/maps/${currentMapId}/layout`);
    if (!r.ok) {
      let m;
      if (r.status === 425)                          m = '✕ Önce premium ısı haritasını tamamlayın — santral simülasyonu ona dayanır.';
      else if (r.status === 404)                     m = '✕ Harita bulunamadı — ısı haritasını yeniden üretin.';
      else if (r.status === 401 || r.status === 403) m = '✕ Oturum gerekli — yeniden giriş yapın.';
      else                                           m = `✕ Simülasyon hatası (${r.status}).`;
      setStatus('failed', m);
      btn.textContent = '⚡ Santral Simülasyonu';
      btn.disabled = false;
      return;
    }
    const data = await r.json();
    addLayoutLayers(data.geojson, data.summary, data.single_line_svg);
    layoutVisible = true;
    btn.classList.add('active');
    btn.textContent = '⚡ Simülasyonu Gizle';
    document.getElementById('layout-legend').style.display = 'block';
  } catch {
    setStatus('failed', '✕ Simülasyon yüklenemedi — ağ/sunucu hatası.');
    btn.textContent = '⚡ Santral Simülasyonu';
  }
  btn.disabled = false;
}

function addLayoutLayers(geojson, summary, singleLineSvg) {
  removeLayoutLayers();
  clearGridCable();   // premium sim kendi yol-rotalı kablosunu çizer
  map.addSource('lyt-src', { type: 'geojson', data: geojson });

  const layer = (id, type, filter, paint, lyt) => {
    const spec = { id, type, source: 'lyt-src', filter, paint };
    if (lyt) spec.layout = lyt;
    map.addLayer(spec);
  };

  layer('lyt-buildable', 'fill',
    ['==', ['get', 'layer'], 'buildable_area'],
    { 'fill-color': '#14a085', 'fill-opacity': 0.06 });

  layer('lyt-setback', 'line',
    ['==', ['get', 'layer'], 'setback'],
    { 'line-color': '#7a8a99', 'line-width': 1, 'line-dasharray': [1, 2], 'line-opacity': 0.5 });

  layer('lyt-blocks-fill', 'fill',
    ['==', ['get', 'layer'], 'panel_block'],
    { 'fill-color': '#1b3a5b', 'fill-opacity': 0.55 });

  layer('lyt-blocks-line', 'line',
    ['==', ['get', 'layer'], 'panel_block'],
    { 'line-color': '#5b8fc7', 'line-width': 0.5 });

  layer('lyt-roads', 'line',
    ['==', ['get', 'layer'], 'internal_road'],
    { 'line-color': '#d9c089', 'line-width': 1, 'line-dasharray': [3, 2] });

  // Bağlantı hattı — statik arka plan (üzerine akan noktalar binecek)
  layer('lyt-interconnect-bg', 'line',
    ['==', ['get', 'layer'], 'interconnect_route'],
    { 'line-color': '#e8c14f', 'line-width': 3, 'line-opacity': 0.9 });

  layer('lyt-access', 'line',
    ['==', ['get', 'layer'], 'access_route'],
    { 'line-color': '#cfcfcf', 'line-width': 1.5, 'line-dasharray': [2, 2] });

  // OSM iletim hatları — voltaja göre renk
  layer('lyt-osm-lines', 'line',
    ['==', ['get', 'layer'], 'osm_line'],
    { 'line-color': ['step', ['coalesce', ['get', 'kv'], 0], '#666', 66, '#e90', 220, '#d33'], 'line-width': 1.5 });

  // OSM trafo merkezleri — hedef hariç soluk göster
  layer('lyt-osm-subs', 'circle',
    ['all', ['==', ['get', 'layer'], 'osm_substation']],
    { 'circle-radius': 4, 'circle-color': '#933', 'circle-opacity': 0.45, 'circle-stroke-width': 1, 'circle-stroke-color': '#fff', 'circle-stroke-opacity': 0.3 });

  // ── HTML Marker animasyonları ────────────────────────────────────
  // İnverter / trafo pad — turuncu pulse
  for (const f of geojson.features.filter(f => f.properties.layer === 'transformer_pad'))
    _lytMarker('lyt-marker-tx', f.geometry.coordinates, 'Inverter / Trafo Pad');

  // Şalt (POC) — sarı pulse
  for (const f of geojson.features.filter(f => f.properties.layer === 'plant_substation')) {
    const kv = summary?.target_substation_kv;
    _lytMarker('lyt-marker-poc', f.geometry.coordinates, `Şalt (POC)${kv ? ' · ' + kv + ' kV' : ''}`);
  }

  // Hedef trafo merkezi — kırmızı pulse
  const targetSub = geojson.features.find(f => f.properties.layer === 'target_substation');
  if (targetSub) {
    const kv = targetSub.properties.kv;
    _lytMarker('lyt-marker-sub', targetSub.geometry.coordinates,
      `Trafo Merkezi${kv ? ' · ' + kv + ' kV' : ''}`);
  }

  // Akan enerji noktaları + panel shimmer (yeni simülasyon modülü)
  const ic = geojson.features.find(f => f.properties.layer === 'interconnect_route');
  if (ic && typeof simStartSimulation === 'function') {
    simStartSimulation(geojson, summary);
  } else if (ic) {
    _startFlowAnim(ic.geometry.coordinates);  // fallback
  }

  // Sağ panel güncelle
  if (summary) {
    document.getElementById('layout-section').style.display = 'block';
    const syn = summary.synthetic_grid ? ' (tahmini)' : '';
    document.getElementById('lyt-dc-mw').textContent = summary.dc_mw.toFixed(1) + ' MW';
    document.getElementById('lyt-ac-mw').textContent = summary.ac_mw.toFixed(1) + ' MW';
    document.getElementById('lyt-n-tx').textContent  = summary.n_transformers;
    document.getElementById('lyt-km').textContent    = summary.interconnect_km.toFixed(1) + ' km' + syn;
    const subKv = summary.target_substation_kv;
    document.getElementById('lyt-sub-kv').textContent = subKv ? subKv + ' kV' : 'bilinmiyor';

    const e = summary.electrical;
    const elBox = document.getElementById('lyt-elec');
    if (e) {
      const T = (id, v) => { document.getElementById(id).textContent = v; };
      T('le-netac', e.net_ac_mw.toFixed(1) + ' MW');
      T('le-dcac',  e.dc_ac_ratio.toFixed(2));
      T('le-clip',  e.clipping_loss_pct + ' %');
      T('le-loss',  e.total_electrical_loss_pct + ' %');
      T('le-inv',   e.n_inverters + ' × ' + e.inverter_model);
      T('le-str',   e.modules_per_string + ' / ' + e.n_strings.toLocaleString());
      T('le-tx',    e.n_transformers + ' × ' + e.transformer_kva + ' kVA');
      T('le-cab',   e.dc_string_cable_mm2 + ' / ' + e.ac_lv_cable_mm2 + ' / ' + e.mv_cable_mm2 + ' mm²');
      T('le-prot',  (e.dc_string_fuse_a ?? '–') + ' A / ' + (e.ac_breaker_a ?? '–') + ' A');
      T('le-capex', '$' + Math.round(e.equipment_capex_usd).toLocaleString());
      T('le-vrise', e.grid_voltage_rise_pct != null ? e.grid_voltage_rise_pct + ' %' : '—');
      T('le-scmva', e.grid_short_circuit_mva != null ? e.grid_short_circuit_mva + ' MVA' : '—');
      const feas = e.grid_feasible;
      const fEl = document.getElementById('le-feas');
      fEl.textContent = feas == null ? 'belirsiz' : feas ? '✔ UYGUN' : '✕ UYGUN DEĞİL';
      fEl.style.color = feas == null ? '' : feas ? '#3fbf6f' : '#e06363';
      document.getElementById('lyt-sld').innerHTML = singleLineSvg || '';
      elBox.style.display = 'block';
    } else {
      elBox.style.display = 'none';
    }
  }
}

// ── Status ─────────────────────────────────────────────────────────
function setStatus(type, msg) {
  const el = document.getElementById('status-box');
  if (!msg) { el.style.display = 'none'; return; }
  el.className = type;
  el.textContent = msg;
  el.style.display = 'block';
}

async function loadHistory() {
  // placeholder — full impl later
  alert('Geçmiş sayfası yakında.');
}

// ── Override auth handler to gate workspace ────────────────────────
function onAuthChanged() {
  updateAuthUi();
  // If not authed when landing on /ui/solar, force modal
  if (!isAuthed()) {
    openAuthModal('login');
  }
}

// ── Canlı trafo keşif katmanı (kredisiz, premium ısı haritasından bağımsız) ──
let _gridLastKey = '';
let _gridOn = true;
let _gridFeatures = [];      // viewport'taki trafo feature'ları (cable için)
let _gridAnimId = null;      // ⚡ akış rAF
let _gridFlash = [];         // ⚡ HTML marker'ları

// Voltaj rengine göre trafo ikonu (canvas → addImage). 5 sınıf.
const _TX_ICONS = [
  ['tx-grey', '#9aa0a6'], ['tx-blue', '#4da6ff'], ['tx-green', '#4caf50'],
  ['tx-orange', '#ff9800'], ['tx-red', '#e53935'],
];

function _txIconImage(color) {
  const s = 48, c = document.createElement('canvas');
  c.width = s; c.height = s;
  const x = c.getContext('2d');
  x.beginPath(); x.arc(s / 2, s / 2, 20, 0, 7); x.fillStyle = color; x.fill();
  x.lineWidth = 3; x.strokeStyle = '#fff'; x.stroke();
  // IEC trafo glifi — iki iç içe halka (beyaz)
  x.strokeStyle = '#fff'; x.lineWidth = 3.4;
  x.beginPath(); x.arc(s / 2 - 5.5, s / 2, 8, 0, 7); x.stroke();
  x.beginPath(); x.arc(s / 2 + 5.5, s / 2, 8, 0, 7); x.stroke();
  return x.getImageData(0, 0, s, s);
}

function _ensureTxImages() {
  for (const [id, col] of _TX_ICONS)
    if (!map.hasImage(id)) map.addImage(id, _txIconImage(col), { pixelRatio: 2 });
}

function setupGridLayer() {
  if (!map) return;
  _ensureTxImages();
  if (!map.getSource('gridsubs-src')) {
    map.addSource('gridsubs-src', {
      type: 'geojson', data: { type: 'FeatureCollection', features: [] },
    });
    map.addSource('gridcable-src', {
      type: 'geojson', data: { type: 'FeatureCollection', features: [] },
    });

    // Kablo: dış parıltı + kesikli enerji hattı (trafonun ALTINDA çizilir)
    map.addLayer({
      id: 'gridcable-glow', type: 'line', source: 'gridcable-src',
      layout: { 'line-cap': 'round' },
      paint: { 'line-color': '#ffd84d', 'line-width': 9, 'line-blur': 6, 'line-opacity': 0.22 },
    });
    map.addLayer({
      id: 'gridcable-line', type: 'line', source: 'gridcable-src',
      layout: { 'line-cap': 'round' },
      paint: {
        'line-color': '#ffe27a', 'line-width': 2.5,
        'line-dasharray': [1.5, 1.6], 'line-opacity': 0.95,
      },
    });

    // Trafo — voltaj rengine göre ikon
    map.addLayer({
      id: 'gridsubs-ic', type: 'symbol', source: 'gridsubs-src',
      layout: {
        'icon-image': ['step', ['coalesce', ['get', 'kv'], -1],
          'tx-grey', 0, 'tx-blue', 50, 'tx-green', 150, 'tx-orange', 300, 'tx-red'],
        'icon-size': ['interpolate', ['linear'], ['zoom'], 9, 0.34, 14, 0.62],
        'icon-allow-overlap': true, 'icon-ignore-placement': true,
      },
    });
    map.on('click', 'gridsubs-ic', (e) => {
      const p = e.features[0].properties || {};
      const kv = (p.kv === undefined || p.kv === null || p.kv === '')
        ? 'bilinmiyor' : `${p.kv} kV`;
      new maplibregl.Popup({ maxWidth: '240px' })
        .setLngLat(e.lngLat)
        .setHTML(`<b>${p.name || 'Trafo merkezi'}</b><br>Voltaj: ${kv}`
          + `<br><span style="opacity:.6;font-size:11px">OSM power=substation</span>`)
        .addTo(map);
    });
    map.on('mouseenter', 'gridsubs-ic', () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', 'gridsubs-ic', () => { map.getCanvas().style.cursor = ''; });
  }
  const lg = document.getElementById('grid-legend');
  if (lg) lg.style.display = _gridOn ? 'block' : 'none';
  refreshGridSubs();
}

// ── Kablo + akan ⚡ elektrik (keşif modu; premium sim'den bağımsız) ──
function _clearGridFlow() {
  if (_gridAnimId) { cancelAnimationFrame(_gridAnimId); _gridAnimId = null; }
  for (const m of _gridFlash) m.remove();
  _gridFlash = [];
}

function clearGridCable() {
  _clearGridFlow();
  const s = map && map.getSource('gridcable-src');
  if (s) s.setData({ type: 'FeatureCollection', features: [] });
}

function _polyCentroid(geom) {
  // Polygon → coords[0]; MultiPolygon → coords[0][0]. İlk dış halkaya in.
  let ring = geom.coordinates[0];
  while (Array.isArray(ring[0]) && Array.isArray(ring[0][0])) ring = ring[0];
  let sx = 0, sy = 0, n = ring.length - 1;       // son nokta = ilk (kapanış)
  if (n < 1) return ring[0];
  for (let i = 0; i < n; i++) { sx += ring[i][0]; sy += ring[i][1]; }
  return [sx / n, sy / n];
}

function _startGridFlow(coords) {
  _clearGridFlow();
  if (!coords || coords.length < 2) return;
  const A = coords[0], B = coords[1];
  const N = 3, PERIOD = 6.0;                      // yavaş yavaş akan elektrik
  for (let i = 0; i < N; i++) {
    const el = Object.assign(document.createElement('div'),
      { className: 'grid-flash', textContent: '⚡' });
    _gridFlash.push(new maplibregl.Marker({ element: el, anchor: 'center' })
      .setLngLat(A).addTo(map));
  }
  let t0 = null;
  function frame(ts) {
    if (!t0) t0 = ts;
    const base = ((ts - t0) / 1000 % PERIOD) / PERIOD;
    for (let i = 0; i < N; i++) {
      const t = (base + i / N) % 1;
      _gridFlash[i].setLngLat([A[0] + t * (B[0] - A[0]), A[1] + t * (B[1] - A[1])]);
    }
    _gridAnimId = requestAnimationFrame(frame);
  }
  _gridAnimId = requestAnimationFrame(frame);
}

function updateGridCable() {
  const s = map && map.getSource('gridcable-src');
  if (!s) return;
  // Premium sim açık veya seçim/trafo yoksa keşif kablosu gösterilmez
  if (!_gridOn || layoutVisible || !currentPolygon || !_gridFeatures.length) {
    clearGridCable();
    return;
  }
  const c = _polyCentroid(currentPolygon);
  let best = null, bestD = Infinity;
  for (const f of _gridFeatures) {
    const g = f.geometry && f.geometry.coordinates;
    if (!g) continue;
    const dx = g[0] - c[0], dy = g[1] - c[1], d = dx * dx + dy * dy;
    if (d < bestD) { bestD = d; best = g; }
  }
  if (!best) { clearGridCable(); return; }
  s.setData({
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: [c, best] },
    properties: {},
  });
  _startGridFlow([c, best]);
}

async function refreshGridSubs() {
  const src = map && map.getSource('gridsubs-src');
  if (!src) return;
  const hint = document.getElementById('grid-hint');
  const empty = { type: 'FeatureCollection', features: [] };

  if (!_gridOn || !isAuthed()) {
    src.setData(empty);
    _gridFeatures = []; updateGridCable();
    if (hint) hint.style.display = 'none';
    return;
  }
  if (map.getZoom() < 8) {
    src.setData(empty);
    _gridFeatures = []; updateGridCable();
    _gridLastKey = '';
    if (hint) { hint.textContent = '🔌 Trafoları görmek için biraz yakınlaşın'; hint.style.display = 'block'; }
    return;
  }

  const b = map.getBounds();
  const bounds = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
  const bbox = bounds.map(v => v.toFixed(4)).join(',');
  const key = bounds.map(v => v.toFixed(2)).join(',');
  if (key === _gridLastKey) return;
  _gridLastKey = key;

  try {
    const r = await apiFetch(`/api/v1/grid/substations?bbox=${bbox}`);
    if (!r.ok) { _gridLastKey = ''; return; }
    const fc = await r.json();
    if (fc.capped) {
      src.setData(empty);
      _gridFeatures = []; updateGridCable();
      _gridLastKey = '';
      if (hint) { hint.textContent = '🔌 Trafoları görmek için yakınlaşın'; hint.style.display = 'block'; }
      return;
    }
    _gridFeatures = fc.features || [];
    src.setData({ type: 'FeatureCollection', features: _gridFeatures });
    updateGridCable();
    if (hint) {
      hint.textContent = fc.count ? `🔌 ${fc.count} trafo` : '🔌 Bu alanda trafo yok';
      hint.style.display = 'block';
    }
  } catch {
    _gridLastKey = '';  // ağ hatası — bir sonraki harekette tekrar dene
  }
}

function toggleGridLayer(on) {
  _gridOn = on;
  _gridLastKey = '';
  const lg = document.getElementById('grid-legend');
  if (lg) lg.style.display = on ? 'block' : 'none';
  refreshGridSubs();
}

// ── Yasak-bölge maske katmanı + çizim kilidi (Sprint 14, kredisiz) ──
// Kırmızı taralı maske = ESA hard-LC + eğim>limit + WDPA hard + askeri.
// Trafo & premium ısı haritası katmanlarından TAMAMEN bağımsız.
let _cmaskOn = true;
let _cmaskLastKey = '';

// "Yasak" rozeti — kırmızı daire + çapraz çizgi (uluslararası "no").
// Canvas image: text-glyph gerektirmez → her basemap'te (uydu dahil) çalışır.
function _cmaskBanIcon() {
  const s = 44, c = document.createElement('canvas');
  c.width = s; c.height = s;
  const x = c.getContext('2d');
  x.clearRect(0, 0, s, s);
  const r = 17;
  x.lineWidth = 5;
  x.strokeStyle = '#e53935';
  x.beginPath(); x.arc(s / 2, s / 2, r, 0, 7); x.stroke();
  const d = r * Math.SQRT1_2;
  x.beginPath();
  x.moveTo(s / 2 - d, s / 2 - d); x.lineTo(s / 2 + d, s / 2 + d);
  x.stroke();
  return x.getImageData(0, 0, s, s);
}

function setupConstraintMask() {
  if (!map) return;
  if (!map.hasImage('cmask-ban'))
    map.addImage('cmask-ban', _cmaskBanIcon(), { pixelRatio: 2 });
  if (!map.getSource('cmask-src')) {
    map.addSource('cmask-src', {
      type: 'geojson', data: { type: 'FeatureCollection', features: [] },
    });
    // Koyu opak örtü → bölge "kapalı/devre dışı" görünür (doğal banned).
    map.addLayer({
      id: 'cmask-fill', type: 'fill', source: 'cmask-src',
      paint: { 'fill-color': '#0a0e14', 'fill-opacity': 0.62 },
    });
    map.addLayer({
      id: 'cmask-line', type: 'line', source: 'cmask-src',
      paint: { 'line-color': '#e53935', 'line-width': 1.4, 'line-opacity': 0.9 },
    });
    map.addLayer({
      id: 'cmask-icon', type: 'symbol', source: 'cmask-src',
      layout: {
        'icon-image': 'cmask-ban',
        'icon-size': ['interpolate', ['linear'], ['zoom'], 8, 0.35, 14, 0.7],
        'icon-allow-overlap': false, 'icon-ignore-placement': false,
        'symbol-placement': 'point',
      },
    });
    map.on('click', 'cmask-fill', (e) => {
      const p = e.features[0].properties || {};
      new maplibregl.Popup({ maxWidth: '300px' })
        .setLngLat(e.lngLat)
        .setHTML(`<div style="font-family:system-ui;font-size:13px;line-height:1.6">
          <b style="color:#e53935;display:block;margin-bottom:3px">🚫 SEÇİLEMEZ ALAN</b>
          ${p.reason || 'Kesin yasak bölge'}</div>`)
        .addTo(map);
    });
    map.on('mouseenter', 'cmask-fill', () => { map.getCanvas().style.cursor = 'not-allowed'; });
    map.on('mouseleave', 'cmask-fill', () => { map.getCanvas().style.cursor = ''; });
  }
  const lg = document.getElementById('cmask-legend');
  if (lg) lg.style.display = _cmaskOn ? 'block' : 'none';
  refreshConstraintMask();
}

function _cmaskCountry() {
  const el = document.getElementById('country-code');
  return ((el && el.value) || 'DEFAULT').toUpperCase() || 'DEFAULT';
}

async function refreshConstraintMask() {
  const src = map && map.getSource('cmask-src');
  if (!src) return;
  const hint = document.getElementById('cmask-hint');
  const empty = { type: 'FeatureCollection', features: [] };

  if (!_cmaskOn || !isAuthed()) {
    src.setData(empty);
    if (hint) hint.style.display = 'none';
    return;
  }
  if (map.getZoom() < 8) {
    src.setData(empty);
    _cmaskLastKey = '';
    if (hint) { hint.textContent = '🚫 Yasak bölgeleri görmek için yakınlaşın'; hint.style.display = 'block'; }
    return;
  }

  const b = map.getBounds();
  const bnd = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
  const bbox = bnd.map(v => v.toFixed(4)).join(',');
  const key = bnd.map(v => v.toFixed(2)).join(',') + ':' + _cmaskCountry();
  if (key === _cmaskLastKey) return;
  _cmaskLastKey = key;

  try {
    const r = await apiFetch(`/api/v1/constraints/mask?bbox=${bbox}&country=${_cmaskCountry()}`);
    if (!r.ok) { _cmaskLastKey = ''; return; }
    const fc = await r.json();
    if (fc.capped) {
      src.setData(empty);
      _cmaskLastKey = '';
      if (hint) { hint.textContent = '🚫 Yasak bölgeleri görmek için yakınlaşın'; hint.style.display = 'block'; }
      return;
    }
    src.setData({ type: 'FeatureCollection', features: fc.features || [] });
    if (hint) {
      let msg = fc.count ? `🚫 ${fc.count} yasak bölge` : '✓ Bu görünümde yasak alan yok';
      if (fc.partial) {
        const src = fc.sources || [];
        const eksik = [];
        if (!src.includes('terrain')) eksik.push('arazi/eğim');
        if (!src.includes('osm')) eksik.push('koruma/askeri');
        msg += ` ⚠ kısmi (${eksik.join(' + ') || 'bazı katmanlar'} alınamadı)`;
      }
      hint.textContent = msg;
      hint.style.display = 'block';
    }
  } catch {
    _cmaskLastKey = '';   // ağ hatası — bir sonraki harekette tekrar dene
  }
}

function toggleConstraintMask(on) {
  _cmaskOn = on;
  _cmaskLastKey = '';
  const lg = document.getElementById('cmask-legend');
  if (lg) lg.style.display = on ? 'block' : 'none';
  refreshConstraintMask();
}

// Bir ekran noktası (lngLat) yasak maske içinde mi? → sebep | null.
// queryRenderedFeatures yalnız görünür+yüklü 'cmask-fill'i sorgular;
// backend legal.py (skor 0) son guard olarak yine devrede.
function _cmaskReasonAt(lng, lat) {
  if (!map || !map.getLayer('cmask-fill')) return null;
  const pt = map.project([lng, lat]);
  const hits = map.queryRenderedFeatures(pt, { layers: ['cmask-fill'] });
  return hits.length ? (hits[0].properties.reason || 'Kesin yasak bölge') : null;
}

let _cmaskToastT = null;
function _cmaskToast(msg) {
  const el = document.getElementById('cmask-toast');
  if (!el) return;
  el.textContent = msg;
  el.style.display = 'block';
  if (_cmaskToastT) clearTimeout(_cmaskToastT);
  _cmaskToastT = setTimeout(() => { el.style.display = 'none'; }, 3500);
}

// Bir poligonun köşeleri + merkezi yasak maskeye değiyor mu? → sebep | null
function _cmaskPolygonHit(geom) {
  if (!geom || !geom.coordinates) return null;
  let ring = geom.coordinates[0];
  while (Array.isArray(ring[0]) && Array.isArray(ring[0][0])) ring = ring[0];
  const pts = ring.slice();
  const c = _polyCentroid(geom);
  if (c) pts.push(c);
  for (const p of pts) {
    const why = _cmaskReasonAt(p[0], p[1]);
    if (why) return why;
  }
  return null;
}

// Poligonu "yasak" görünümüne çevirir + analizi kilitli tutar.
function _markPolygonBlocked(reason) {
  if (map.getLayer('polygon-fill'))
    map.setPaintProperty('polygon-fill', 'fill-color', '#e53935');
  if (map.getLayer('polygon-outline'))
    map.setPaintProperty('polygon-outline', 'line-color', '#e53935');
  document.getElementById('analyse-btn').disabled = true;
  setLayoutBtn('hidden');
  setStatus('failed', '🚫 Seçilen alan yasak bölgede: ' + reason);
  _cmaskToast('🚫 ' + reason);
}

// ── Init ───────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  initMap();
  document.getElementById('boundary-q').addEventListener('keydown', e => {
    if (e.key === 'Enter') searchBoundary();
  });
  // Re-check auth state after shared.js inits
  setTimeout(() => {
    if (!isAuthed()) openAuthModal('login');
  }, 100);
});
