// ── GERÇEKÇİ SANTRAL SİMÜLASYONU ─────────────────────────────────
// ⚡ enerji akışı → 💰 para dönüşümü
// 🚛 inşaat tırları + vinçler
// 🏗 panel blokları sıralı inşaat animasyonu
// ⚡ pylon (enerji direği) işaretleri

// Mevcut _startFlowAnim'in yerini alır.
// Çağırmak için: layout simulation toggle'ına bağlanır.

// ── Enerji akışı + para dönüşümü ──────────────────────────────────
function _simStartFlowAnim(coords, plantSubCoords) {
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

  const N = 5;
  const PERIOD = 3.5;

  // Enerji noktaları (⚡) — interconnect hattı boyunca akar
  const bolts = Array.from({ length: N }, () => {
    const el = Object.assign(document.createElement('div'), {
      className: 'sim-flow-energy',
      textContent: '⚡',
    });
    const m = new maplibregl.Marker({ element: el, anchor: 'center' })
      .setLngLat(coords[0]).addTo(map);
    _lytMarkers.push(m);
    return { m, phase: Math.random() * 2 * Math.PI };
  });

  // Para işaretleri (💰) — POC'den sonra saçılır
  const MONEY_N = 10;
  const moneyDots = Array.from({ length: MONEY_N }, (_, i) => {
    const el = Object.assign(document.createElement('div'), {
      className: 'sim-flow-money',
      textContent: ['💵','💰','💲','🪙'][i % 4],
    });
    const angle = (i / MONEY_N) * 2 * Math.PI;
    const spread = 0.0008 + Math.random() * 0.0015;
    const m = new maplibregl.Marker({ element: el, anchor: 'center' })
      .setLngLat(coords[0]).addTo(map);
    _lytMarkers.push(m);
    return { m, angle, spread, offset: Math.random() * 2 * Math.PI };
  });

  let t0 = null;
  let totalElapsed = 0;

  function frame(ts) {
    if (!t0) t0 = ts;
    totalElapsed = (ts - t0) / 1000;

    // ⚡ Enerji noktaları — interconnect boyunca akar
    const traveled = (totalElapsed % PERIOD) / PERIOD * total;
    for (let i = 0; i < N; i++) {
      const offset = traveled + (i / N) * total * 0.3;
      const pos = ptAt(offset);
      bolts[i].m.setLngLat(pos);
    }

    // 💰 Para işaretleri — her birinin kendine özgü yörüngesi
    if (plantSubCoords) {
      for (const d of moneyDots) {
        const t = (totalElapsed * 1.7 + d.offset) % (Math.PI * 2);
        const radius = d.spread * (0.5 + 0.5 * Math.sin(t * 1.3));
        const x = plantSubCoords[0] + Math.cos(d.angle + t * 0.6) * radius;
        const y = plantSubCoords[1] + Math.sin(d.angle + t * 0.4) * radius;
        d.m.setLngLat([x, y]);
      }
    }

    // Panel bloklarında hafif shimmer
    if (map.getLayer('lyt-blocks-fill'))
      map.setPaintProperty('lyt-blocks-fill', 'fill-opacity',
        0.40 + 0.15 * Math.sin(totalElapsed * 1.2));

    _lytAnimId = requestAnimationFrame(frame);
  }
  _lytAnimId = requestAnimationFrame(frame);
}

// ── Tır animasyonu (inşaat lojistiği) ─────────────────────────────
let _simTruckAnimId = null;

function _simTrucks(accessRouteCoords) {
  if (!accessRouteCoords || accessRouteCoords.length < 2) return;

  // Rota uzunluğunu hesapla
  let totalDist = 0;
  const segLens = [];
  for (let i = 1; i < accessRouteCoords.length; i++) {
    const dx = accessRouteCoords[i][0] - accessRouteCoords[i-1][0];
    const dy = accessRouteCoords[i][1] - accessRouteCoords[i-1][1];
    const seg = Math.sqrt(dx*dx + dy*dy);
    segLens.push(seg);
    totalDist += seg;
  }
  if (totalDist < 1e-10) return;

  function ptAtDist(d) {
    d = ((d % totalDist) + totalDist) % totalDist;
    let acc = 0;
    for (let i = 0; i < segLens.length; i++) {
      if (d <= acc + segLens[i]) {
        const t = (d - acc) / segLens[i];
        return [
          accessRouteCoords[i][0] + t * (accessRouteCoords[i+1][0] - accessRouteCoords[i][0]),
          accessRouteCoords[i][1] + t * (accessRouteCoords[i+1][1] - accessRouteCoords[i][1]),
        ];
      }
      acc += segLens[i];
    }
    return accessRouteCoords[accessRouteCoords.length - 1];
  }

  // Yön bulma — hangi yöne gittiğini anlamak için
  function headingAt(d) {
    const p1 = ptAtDist(d - 0.001);
    const p2 = ptAtDist(d + 0.001);
    if (!p1 || !p2) return 0;
    return Math.atan2(p2[1] - p1[1], p2[0] - p1[0]) * 180 / Math.PI;
  }

  const N_TRUCKS = 3;
  const trucks = Array.from({ length: N_TRUCKS }, () => {
    const el = Object.assign(document.createElement('div'), {
      className: 'sim-truck',
    });
    // Tır gövdesi
    el.innerHTML = `<div class="sim-truck-body">
      <div class="sim-truck-cab"></div>
      <div class="sim-truck-trailer"></div>
    </div>`;
    const m = new maplibregl.Marker({ element: el, anchor: 'center' })
      .setLngLat(accessRouteCoords[0]).addTo(map);
    _lytMarkers.push(m);
    return { m, offset: (Math.random() * totalDist) };
  });

  let t0 = null;
  function frame(ts) {
    if (!t0) t0 = ts;
    const elapsed = (ts - t0) / 1000;
    const SPEED = 8; // saniyede ne kadar mesafe
    for (const t of trucks) {
      const d = (elapsed * SPEED + t.offset) % totalDist;
      t.m.setLngLat(ptAtDist(d));
      // Yöne göre döndür
      const h = headingAt(d);
      const body = t.m.getElement().querySelector('.sim-truck-body');
      if (body) body.style.transform = `rotate(${h}deg)`;
    }
    _simTruckAnimId = requestAnimationFrame(frame);
  }
  _simTruckAnimId = requestAnimationFrame(frame);
}
let _simConstrInterval = null;
function _simConstruction(geojson) {
  const blocks = (geojson.features || [])
    .filter(f => f.properties.layer === 'panel_block');
  if (!blocks.length) return;

  // Tüm blokları gizli başlat (transparan)
  const PHASES = 6;
  const blocksPerPhase = Math.ceil(blocks.length / PHASES);

  // Her fazda bir grup bloğu opak yap
  let phase = 0;
  if (_simConstrInterval) clearInterval(_simConstrInterval);

  // Önce tüm blokları başlangıç durumuna getir
  if (map.getLayer('lyt-blocks-fill'))
    map.setPaintProperty('lyt-blocks-fill', 'fill-opacity', 0.05);
  if (map.getLayer('lyt-blocks-line'))
    map.setPaintProperty('lyt-blocks-line', 'line-opacity', 0.15);

  // İlerleme çubuğu
  _simAddProgressBar();

  _simConstrInterval = setInterval(() => {
    phase++;
    if (phase > PHASES) {
      clearInterval(_simConstrInterval);
      _simConstrInterval = null;
      // Normal shimmer'a geri dön
      _simUpdateProgress(1.0);
      setTimeout(() => _simRemoveProgressBar(), 2000);
      return;
    }
    const opacity = 0.25 + (phase / PHASES) * 0.55;
    const lineOp = 0.15 + (phase / PHASES) * 0.85;
    if (map.getLayer('lyt-blocks-fill'))
      map.setPaintProperty('lyt-blocks-fill', 'fill-opacity', opacity);
    if (map.getLayer('lyt-blocks-line'))
      map.setPaintProperty('lyt-blocks-line', 'line-opacity', lineOp);
    _simUpdateProgress(phase / PHASES);
  }, 700);
}

// ── İnşaat ilerleme çubuğu ────────────────────────────────────────
function _simAddProgressBar() {
  let el = document.getElementById('sim-progress');
  if (!el) {
    el = document.createElement('div');
    el.id = 'sim-progress';
    el.className = 'sim-progress-bar';
    el.innerHTML = `
      <div class="sim-progress-label">🏗 İNŞAAT</div>
      <div class="sim-progress-track">
        <div class="sim-progress-fill" id="sim-progress-fill"></div>
      </div>
    `;
    document.getElementById('map-area').appendChild(el);
  }
  el.style.display = 'block';
  const fill = document.getElementById('sim-progress-fill');
  if (fill) fill.style.width = '0%';
}

function _simUpdateProgress(pct) {
  const fill = document.getElementById('sim-progress-fill');
  if (fill) fill.style.width = (pct * 100) + '%';
}

function _simRemoveProgressBar() {
  const el = document.getElementById('sim-progress');
  if (el) el.style.display = 'none';
}

// ── Pylon (enerji direği) markerları ──────────────────────────────
function _simPylons(interconnectCoords) {
  if (!interconnectCoords || interconnectCoords.length < 2) return;
  // Her ~1.5 km'de bir direk
  const PYLON_SPACING_KM = 0.002;  // yaklaşık 200m (enlem/boylam)
  let cumDist = 0;
  const pylons = [];
  for (let i = 1; i < interconnectCoords.length; i++) {
    const dx = interconnectCoords[i][0] - interconnectCoords[i-1][0];
    const dy = interconnectCoords[i][1] - interconnectCoords[i-1][1];
    const seg = Math.sqrt(dx*dx + dy*dy);
    let placed = cumDist;
    while (placed + PYLON_SPACING_KM < cumDist + seg) {
      placed += PYLON_SPACING_KM;
      const t = (placed - cumDist) / seg;
      const x = interconnectCoords[i-1][0] + t * dx;
      const y = interconnectCoords[i-1][1] + t * dy;
      const el = Object.assign(document.createElement('div'), {
        className: 'sim-pylon',
      });
      const m = new maplibregl.Marker({ element: el, anchor: 'bottom' })
        .setLngLat([x, y]).addTo(map);
      _lytMarkers.push(m);
      pylons.push(m);
    }
    cumDist += seg;
  }
  return pylons;
}

// ── Simülasyonu temizle ──────────────────────────────────────────
function _simClearAll() {
  if (_simTruckAnimId) { cancelAnimationFrame(_simTruckAnimId); _simTruckAnimId = null; }
  if (_simConstrInterval) { clearInterval(_simConstrInterval); _simConstrInterval = null; }
  _simRemoveProgressBar();
  // Normal clear zaten _lytMarkers'ı temizler
}

// ── Ana simülasyon başlatıcı (addLayoutLayers sonunda çağrılır) ──
function simStartSimulation(geojson) {
  if (!geojson || !geojson.features) return;

  const ic = geojson.features.find(f => f.properties.layer === 'interconnect_route');
  const ps = geojson.features.find(f => f.properties.layer === 'plant_substation');
  const ar = geojson.features.find(f => f.properties.layer === 'access_route');

  const plantSubCoords = ps ? ps.geometry.coordinates : null;

  // Enerji akışı + para dönüşümü
  if (ic) _simStartFlowAnim(ic.geometry.coordinates, plantSubCoords);

  // Tır animasyonu (inşaat lojistiği)
  if (ar) _simTrucks(ar.geometry.coordinates);

  // İnşaat aşaması: panel blokları sırayla dolsun
  _simConstruction(geojson);

  // Pylon (enerji direği) markerları
  if (ic) _simPylons(ic.geometry.coordinates);
}

// ── Simülasyon başlatma (energy flow + trucks + construction + pylons) ──
// simStartSimulation çağrılır; eski _startFlowAnim artık kullanılmaz.
function simStartSimulation(geojson, summary) {
  // Enerji akışı
  const ic = geojson.features.find(f => f.properties.layer === 'interconnect_route');
  const sub = geojson.features.find(f => f.properties.layer === 'plant_substation');
  if (ic) _simStartFlowAnim(ic.geometry.coordinates, sub?.geometry.coordinates);

  // Tırlar
  const acc = geojson.features.find(f => f.properties.layer === 'access_route');
  if (acc) _simTrucks(acc.geometry.coordinates);

  // İnşaat animasyonu
  _simConstruction(geojson);

  // Pylon'lar
  if (ic) _simPylons(ic.geometry.coordinates);
}
