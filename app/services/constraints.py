"""
GeoHan viewport yasak-bölge maske servisi (Sprint 14).

`forbidden_mask_in_bbox(bbox, country_code)` — kredisiz, MCDA skorundan
bağımsız. Bir harita görünümü (bbox) için "kesin yasak / seçilemez" alanları
GeoJSON poligon (MultiPolygon) olarak döner. Frontend bunu kırmızı maske
katmanı çizmek ve o bölgede poligon çizimini kilitlemek için kullanır.

Kapsam (kullanıcı kararı, Sprint 14):
  - ESA WorldCover hard-LC: {70,80,90,95} (su/kar/sulak/mangrov)
                          + 50 (yapılaşmış/kentsel — EVRENSEL)
                          + ülke country_rules.forbidden_lc (TR'de +10,40 …)
  - Eğim > ülke max_slope_pct (Copernicus DEM GLO30)
  - WDPA korunan alan IUCN Ia–IV (içinde) + askeri bölge (hard tipler)

Soft-block (WDPA tampon, soft LC) ve YOL ERİŞİMİ maskeye GİRMEZ — yol erişimi
Sprint 13'te bilinçli olarak ağır-ceza (hard-block değil); maskeye eklemek
pilot kalibrasyonunu bozar.

İki bağımsız kaynak; biri patlarsa diğeri yine döner (graceful degradation):
  - terrain : GEE (lokalde/GEE yoksa atlanır → partial=True)
  - osm     : OSM Overpass (ağ yoksa atlanır → partial=True)

Disk cache: bbox 0.05° ızgaraya snap + country_code. terrain değişmez, OSM
korunan/askeri sınırlar nadiren değişir → tüm kaynaklar başarılıysa uzun TTL;
partial ise kısa TTL (yakında yeniden dene).
"""

import math

import numpy as np
from rasterio.features import shapes as _rasterio_shapes
from rasterio.transform import from_bounds
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

import osmnx as ox

try:                                   # osmnx 2.x: eşleşme yoksa bunu fırlatır
    from osmnx._errors import InsufficientResponseError
except Exception:                      # sürüm değişirse koddan düşme
    class InsufficientResponseError(Exception):
        pass

from app.config import settings
from app.services import baked, cache
from app.services.heatmap import _terrain_raster
from app.services.legal import _MIL_HARD, _WDPA_HARD_IUCN, _norm_iucn, _rules_for

# Trafo keşif katmanıyla aynı konvansiyon — kıta-ölçek dump'ı önler.
BBOX_MAX_DEG = 1.6

# bbox cache snap ızgarası (°) — küçük pan'larda cache isabeti yüksek.
_SNAP = 0.05

# Maske GEE çözünürlüğü — heatmap'in 250m tabanından AYRI: yasak maske
# "tam burada kurulur mu" sorusudur, ince detay ister. DEM ~30m native.
# Zoom'a göre otomatik: küçük viewport → ~30m (ince sınır), geniş viewport →
# GEE 250k-piksel bütçesine göre kabalaşır (zaten o zoom'da detay görünmez).
_MASK_GEE_MAX_PIXELS = 250_000
_MASK_MIN_RES_M = 30

# Ülkeden bağımsız global hard LC + evrensel yapılaşmış (kullanıcı kararı).
_GLOBAL_HARD_LC = {70, 80, 90, 95}
_BUILTUP_LC = 50

_LC_LABEL: dict[int, str] = {
    10: "Orman",
    40: "Tarım Arazisi",
    50: "Yerleşim / Sanayi Alanı",
    70: "Kar / Buz Alanı",
    80: "Su Yüzeyi",
    90: "Sulak Alan",
    95: "Mangrov Alanı",
}


# ─── YARDIMCI ────────────────────────────────────────────────────────────────

def _snap_bbox(minlon: float, minlat: float,
               maxlon: float, maxlat: float) -> tuple[float, float, float, float]:
    """bbox'u _SNAP ızgarasına dışa doğru genişletir (cache anahtarı sabitlenir)."""
    return (
        round(math.floor(minlon / _SNAP) * _SNAP, 4),
        round(math.floor(minlat / _SNAP) * _SNAP, 4),
        round(math.ceil(maxlon / _SNAP) * _SNAP, 4),
        round(math.ceil(maxlat / _SNAP) * _SNAP, 4),
    )


def _mask_resolution(minlon: float, minlat: float,
                     maxlon: float, maxlat: float) -> int:
    """GEE örnekleme çözünürlüğü (m). Taban 30m (DEM native); viewport
    GEE 250k-piksel bütçesini aşarsa otomatik kabalaşır. heatmap'in 250m
    tabanlı _auto_resolution'ından bağımsız (maske ince detay ister)."""
    lat_c = (minlat + maxlat) / 2
    rows = (maxlat - minlat) * 111_000 / _MASK_MIN_RES_M
    cols = ((maxlon - minlon) * 111_000
            * math.cos(math.radians(lat_c)) / _MASK_MIN_RES_M)
    res = float(_MASK_MIN_RES_M)
    pixels = rows * cols
    if pixels > _MASK_GEE_MAX_PIXELS:
        res = _MASK_MIN_RES_M * math.sqrt(pixels / _MASK_GEE_MAX_PIXELS)
        res = math.ceil(res / 10) * 10          # 10 m katına yuvarla
    return max(int(res), _MASK_MIN_RES_M)


def _safe_name(val) -> str | None:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = str(val).strip()
    return s or None


def _lc_reason(code: int, country_code: str) -> str:
    label = _LC_LABEL.get(code, f"ESA Arazi Sınıfı {code}")
    if code in _GLOBAL_HARD_LC or code == _BUILTUP_LC:
        return f"{label} — GES kurulamaz (kesin yasak)"
    return f"{label} — {country_code} ülke kuralında yasak"


def _mask_to_feature(mask: np.ndarray, transform, kind: str,
                     reason: str) -> dict | None:
    """Boolean rasterı tek MultiPolygon GeoJSON Feature'a çevirir.

    Aynı kategori parçaları birleştirilir (unary_union) → az feature, küçük
    payload, frontend'de tek tıkla-popup. Küçük slivers atılır, sınır sadeleşir.
    """
    if not mask.any():
        return None

    px = abs(transform.a)
    py = abs(transform.e)
    min_area = px * py * 2.0          # alt-2px speck'leri at (30m'de gürültü)
    polys: list = []
    for geom_dict, val in _rasterio_shapes(mask.astype(np.uint8),
                                           transform=transform):
        if val != 1:
            continue
        g = shape(geom_dict)
        if not g.is_valid:
            g = g.buffer(0)
        if g.is_empty or g.area < min_area:
            continue
        polys.append(g)

    if not polys:
        return None

    merged = unary_union(polys)
    # ~1.2px: 30m örneklemenin merdiven artefaktını gerçek sınıra yumuşatır
    # (incelik çözünürlükten gelir; düşük tol → 50k+ vertex/payload şişer).
    merged = merged.simplify(max(px, py) * 1.2, preserve_topology=True)
    if merged.is_empty:
        return None

    return {
        "type": "Feature",
        "geometry": mapping(merged),
        "properties": {"kind": kind, "reason": reason, "block_type": "hard"},
    }


# ─── KAYNAK 1: TERRAIN (GEE — ESA LC + eğim) ─────────────────────────────────

def _terrain_forbidden(minlon: float, minlat: float,
                       maxlon: float, maxlat: float,
                       country_code: str) -> list[dict]:
    """GEE'den LC + eğim alıp yasak kategorileri poligonize eder.

    `heatmap._terrain_raster` + `_auto_resolution` aynen kullanılır — GEE
    çağrı mantığı tek yerde, drift olmaz. GEE yoksa çağıran try/except yakalar.
    """
    res = _mask_resolution(minlon, minlat, maxlon, maxlat)
    slope_deg, _aspect, lc = _terrain_raster(minlon, minlat, maxlon, maxlat, res)
    rows, cols = slope_deg.shape
    slope_pct = np.tan(np.radians(slope_deg)) * 100.0

    # legal._rules_for: import'ta utf-8 ile yüklü; legal.py analizde de aynı
    # kuralları kullanır → maske ↔ skor drift yok, Windows encoding bug yok.
    rules = _rules_for(country_code)
    max_slope = rules.get("max_slope_pct", 20)
    forbidden_lc = (
        _GLOBAL_HARD_LC | {_BUILTUP_LC} | set(rules.get("forbidden_lc", []))
    )

    tf = from_bounds(minlon, minlat, maxlon, maxlat, cols, rows)
    feats: list[dict] = []

    present = {int(c) for c in np.unique(lc)} & forbidden_lc
    for code in sorted(present):
        f = _mask_to_feature(lc == code, tf, kind="lc",
                             reason=_lc_reason(code, country_code))
        if f:
            feats.append(f)

    f = _mask_to_feature(
        slope_pct > max_slope, tf, kind="slope",
        reason=f"Eğim > %{max_slope} ({country_code}) — şev/erozyon riski, GES kurulamaz",
    )
    if f:
        feats.append(f)

    return feats


# ─── KAYNAK 2: OSM (WDPA korunan alan + askeri bölge) ────────────────────────

def _osm_forbidden(minlon: float, minlat: float,
                   maxlon: float, maxlat: float) -> list[dict]:
    """OSM Overpass — bbox içindeki hard WDPA + hard askeri poligonlar.

    legal.py sınıflama sabitleri (_WDPA_HARD_IUCN/_MIL_HARD/_norm_iucn) aynen
    kullanılır → maske ile analiz-skoru aynı yasak tanımını paylaşır, drift yok.
    Yalnız Polygon/MultiPolygon geometriler maskeye girer (nokta/çizgi atılır).
    """
    # osmnx 2.x bbox sırası: (left, bottom, right, top) — grid.py ile aynı.
    try:
        gdf = ox.features_from_bbox(
            (minlon, minlat, maxlon, maxlat),
            tags={"boundary": ["protected_area"], "military": True},
        )
    except InsufficientResponseError:
        # bbox'ta WDPA/askeri YOK — geçerli boş sonuç, kaynak hatası DEĞİL.
        # (Aksi halde forbidden_mask except'i partial=True yapar = yanlış.)
        return []

    feats: list[dict] = []
    for _, row in gdf.iterrows():
        geom = row.geometry
        if (geom is None or geom.is_empty
                or geom.geom_type not in ("Polygon", "MultiPolygon")):
            continue

        boundary = row.get("boundary")
        mil = row.get("military")
        if isinstance(mil, float) and math.isnan(mil):
            mil = None

        if boundary == "protected_area":
            iucn = _norm_iucn(row.get("protect_class") or row.get("iucn_level"))
            if iucn not in _WDPA_HARD_IUCN:
                continue   # soft WDPA maskeye girmez (kullanıcı kararı)
            name = _safe_name(row.get("name")) or "korunan alan"
            kind, reason = "wdpa", (
                f"WDPA korunan alan '{name}' (IUCN {iucn}) — kesin yasak"
            )
        elif mil in _MIL_HARD:
            name = _safe_name(row.get("name"))
            suffix = f", {name}" if name else ""
            kind, reason = "military", (
                f"Askeri bölge ({mil}{suffix}) — kesin yasak"
            )
        else:
            continue

        g = geom if geom.is_valid else geom.buffer(0)
        if g.is_empty:
            continue
        g = g.simplify(0.0003, preserve_topology=True)   # ~30 m
        if g.is_empty:
            continue

        feats.append({
            "type": "Feature",
            "geometry": mapping(g),
            "properties": {"kind": kind, "reason": reason,
                           "block_type": "hard"},
        })

    return feats


# ─── KAYNAK 2b: OSM seçici (baked PostGIS → canlı Overpass fallback) ──────────

def _osm_forbidden_source(minlon: float, minlat: float,
                          maxlon: float, maxlat: float,
                          country_code: str) -> list[dict]:
    """WDPA + askeri yasak poligonları. Baked PostGIS katmanı yüklüyse oradan
    (hızlı, ban-bağımsız); katman hiç yüklenmemişse (`BakedUnavailable`) eski
    canlı Overpass yoluna düşer. Çıktı şekli iki yolda da aynı."""
    try:
        return baked.forbidden_vectors_in_bbox(
            minlon, minlat, maxlon, maxlat, country_code)
    except baked.BakedUnavailable:
        return _osm_forbidden(minlon, minlat, maxlon, maxlat)


# ─── ANA FONKSİYON ───────────────────────────────────────────────────────────

def forbidden_mask_in_bbox(minlon: float, minlat: float,
                           maxlon: float, maxlat: float,
                           country_code: str = "DEFAULT") -> dict:
    """Viewport yasak-bölge maskesi (kredisiz).

    Dönen: ``{capped, partial, sources, count, features}``
      - capped : bbox çok geniş → frontend yakınlaşmalı (boş döner)
      - partial: bir veya daha çok kaynak atlandı (GEE/ağ yok) — kısmi maske
      - sources: başarılı kaynaklar (["terrain","osm"] alt kümesi)
    """
    if maxlon < minlon:
        minlon, maxlon = maxlon, minlon
    if maxlat < minlat:
        minlat, maxlat = maxlat, minlat

    if ((maxlon - minlon) > BBOX_MAX_DEG
            or (maxlat - minlat) > BBOX_MAX_DEG):
        return {"capped": True, "partial": False, "sources": [],
                "count": 0, "features": []}

    s_minlon, s_minlat, s_maxlon, s_maxlat = _snap_bbox(
        minlon, minlat, maxlon, maxlat)
    cc = (country_code or "DEFAULT").upper()
    ck = {"a": s_minlon, "b": s_minlat, "c": s_maxlon,
          "d": s_maxlat, "cc": cc}

    cached = cache.get("forbidden_mask", **ck)
    if cached is not None:
        return cached

    feats: list[dict] = []
    sources: list[str] = []
    partial = False

    try:
        feats += _terrain_forbidden(s_minlon, s_minlat,
                                    s_maxlon, s_maxlat, cc)
        sources.append("terrain")
    except Exception:
        partial = True   # GEE yok/limit/ağ → maske terrain'siz (kısmi)

    try:
        feats += _osm_forbidden_source(s_minlon, s_minlat,
                                       s_maxlon, s_maxlat, cc)
        sources.append("osm")
    except Exception:
        partial = True   # Baked DB + Overpass ikisi de patladı → maske OSM'siz

    result = {"capped": False, "partial": partial, "sources": sources,
              "count": len(feats), "features": feats}

    # Tam maske → uzun TTL (arazi/koruma değişmez). Kısmi → 12 saat
    # sonra yeniden dene (eksik kaynak toparlanmış olabilir).
    ttl = settings.cache_ttl_wdpa_days if not partial else 0.5
    cache.set("forbidden_mask", result, ttl_days=ttl, **ck)
    return result
