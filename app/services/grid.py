import json
import math
from pathlib import Path

import osmnx as ox
from pyproj import Transformer

try:                                   # osmnx 2.x: eşleşme yoksa bunu fırlatır
    from osmnx._errors import InsufficientResponseError
except Exception:
    class InsufficientResponseError(Exception):
        pass

from app.config import settings
from app.services import baked, cache, routing

_COSTS_PATH = Path(__file__).parent.parent.parent / "config" / "country_costs.json"
_RULES_PATH = Path(__file__).parent.parent.parent / "config" / "country_rules.json"
_COUNTRY_COSTS: dict = {}
_COUNTRY_RULES: dict = {}


def _load_costs() -> dict:
    global _COUNTRY_COSTS
    if not _COUNTRY_COSTS:
        _COUNTRY_COSTS = json.loads(_COSTS_PATH.read_text(encoding="utf-8"))
    return _COUNTRY_COSTS


def _load_rules() -> dict:
    global _COUNTRY_RULES
    if not _COUNTRY_RULES:
        _COUNTRY_RULES = json.loads(_RULES_PATH.read_text(encoding="utf-8"))
    return _COUNTRY_RULES


def _min_grid_kv(country_code: str) -> float:
    rules = _load_rules()
    cc = (country_code or "DEFAULT").upper()
    cfg = rules.get(cc) or rules.get("DEFAULT", {})
    return float(cfg.get("min_grid_kv", 0))


def _parse_voltage_kv(raw) -> float | None:
    """OSM voltage tag → maks kV. None döner → eksik/geçersiz."""
    if raw is None:
        return None
    if isinstance(raw, float) and math.isnan(raw):
        return None
    vals = []
    for part in str(raw).replace(",", ";").split(";"):
        try:
            vals.append(float(part.strip()))
        except ValueError:
            pass
    if not vals:
        return None
    return max(vals) / 1000.0  # OSM volt → kV


def _reliability_to_km(reliability: float) -> float:
    """Grid reliability (0-1) → estimated nearest substation distance (km).

    Calibrated against real infrastructure benchmarks:
      DE=0.998 → ~3km, TR=0.88 → ~19km, NG=0.55 → ~53km,
      ML=0.45 → ~62km, NE=0.2 → ~82km
    """
    r = max(0.0, min(1.0, reliability))
    return round(3.0 + 95.0 * (1.0 - r) ** 0.7, 1)


def _utm_transformer(lat: float, lon: float) -> tuple[Transformer, float, float]:
    zone = int((lon + 180) / 6) + 1
    epsg = 32600 + zone if lat >= 0 else 32700 + zone
    tr = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    px, py = tr.transform(lon, lat)
    return tr, px, py


# Viewport keşif katmanı: bu dereceden büyük bbox reddedilir → frontend
# "yakınlaş" der. ~1.6° ≈ ~150-180 km — OpenInfraMap benzeri bölgesel
# yükleme (bölgesel zoom'da trafolar gelir); kıta-ölçek dump yine önlenir.
SUBSTATION_BBOX_MAX_DEG = 1.6


def substations_in_bbox(
    minlon: float, minlat: float, maxlon: float, maxlat: float
) -> dict:
    """Viewport trafo keşif katmanı (kredisiz, MCDA skorundan bağımsız).

    Harita görünümündeki OSM `power=substation` noktalarını döner. Çok
    geniş bbox → ``{"capped": True, "features": []}`` (frontend yakınlaşır).
    Yuvarlanmış bbox ile cache'lenir (OSM TTL).
    """
    if maxlon < minlon:
        minlon, maxlon = maxlon, minlon
    if maxlat < minlat:
        minlat, maxlat = maxlat, minlat

    if (
        (maxlon - minlon) > SUBSTATION_BBOX_MAX_DEG
        or (maxlat - minlat) > SUBSTATION_BBOX_MAX_DEG
    ):
        return {"capped": True, "count": 0, "features": []}

    ck = {
        "a": round(minlon, 2), "b": round(minlat, 2),
        "c": round(maxlon, 2), "d": round(maxlat, 2),
    }
    cached = cache.get("subs_bbox", **ck)
    if cached is not None:
        return cached

    # Baked PostGIS katmanı yüklüyse oradan (hızlı, ban-bağımsız).
    try:
        feats = baked.substations_in_bbox_db(minlon, minlat, maxlon, maxlat)
        result = {"capped": False, "count": len(feats), "features": feats}
        cache.set("subs_bbox", result,
                  ttl_days=settings.cache_ttl_osm_days, **ck)
        return result
    except baked.BakedUnavailable:
        pass   # katman yok → eski canlı Overpass yoluna düş

    feats: list = []
    fetched = False
    try:
        # osmnx 2.x bbox sırası: (left, bottom, right, top)
        gdf = ox.features_from_bbox(
            (minlon, minlat, maxlon, maxlat),
            tags={"power": ["substation"]},
        )
        has_voltage = "voltage" in gdf.columns
        for _, row in gdf.iterrows():
            g = row.geometry
            if g is None or g.is_empty:
                continue
            c = g if g.geom_type == "Point" else g.centroid
            kv = _parse_voltage_kv(row["voltage"]) if has_voltage else None
            name = str(row.get("name") or "")
            feats.append({
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [round(c.x, 6), round(c.y, 6)],
                },
                "properties": {"kv": kv, "name": name},
            })
        fetched = True
    except InsufficientResponseError:
        fetched = True            # bbox'ta trafo yok — geçerli boş, cache'le
    except Exception:
        fetched = False           # geçici Overpass/IO hatası — cache'leme,
                                  # sonraki pan'da tekrar dene (7 gün takılma)

    result = {"capped": False, "count": len(feats), "features": feats}
    if fetched:
        cache.set(
            "subs_bbox", result,
            ttl_days=settings.cache_ttl_osm_days, **ck,
        )
    return result


def nearest_substation_km(
    lat: float,
    lon: float,
    country_code: str = "DEFAULT",
    search_radius_m: int = 100_000,
) -> float:
    """En yakın trafoya **yol mesafesi** (km). 7 gün cache.

    OSM'den (search_radius_m, vars. 100 km) düz-çizgiyle en yakın uygun
    trafoyu seçer, sonra ona OSM yol ağında gerçek rota mesafesini
    hesaplar (routing.route — skor + finansal + sim tek kaynak). Yol/ağ
    yoksa düz-çizgi×detour. Hiç trafo yoksa ülke grid_reliability tahmini.
    """
    clat = round(lat, 3)
    clon = round(lon, 3)

    cached = cache.get("grid", lat=clat, lon=clon)
    if cached is not None:
        return cached

    min_kv = _min_grid_kv(country_code)
    nearest_sub: tuple[float, float] | None = None  # (sub_lat, sub_lon)

    try:
        # Baked PostGIS KNN — 100 km Overpass sorgusunu (ban tetikleyici) kaldırır.
        nearest_sub = baked.nearest_substation_db(
            lat, lon, min_kv=min_kv, search_radius_m=search_radius_m)
    except baked.BakedUnavailable:
        # Katman yok → eski canlı Overpass yolu (düz-çizgi en yakın).
        tr, px, py = _utm_transformer(lat, lon)
        try:
            gdf = ox.features_from_point(
                (lat, lon),
                tags={"power": ["substation"]},
                dist=search_radius_m,
            )
            min_d = float("inf")
            has_voltage = "voltage" in gdf.columns
            for _, row in gdf.iterrows():
                if min_kv > 0 and has_voltage:
                    kv = _parse_voltage_kv(row["voltage"])
                    if kv is not None and kv < min_kv:
                        continue
                g = row.geometry
                c = g if g.geom_type == "Point" else g.centroid
                ex, ey = tr.transform(c.x, c.y)
                d = math.hypot(px - ex, py - ey)
                if d < min_d:
                    min_d = d
                    nearest_sub = (c.y, c.x)  # (lat, lon)
        except Exception:
            nearest_sub = None

    costs = _load_costs()
    cc = (country_code or "DEFAULT").upper()
    cfg = costs.get(cc) or costs.get("DEFAULT", {})

    if nearest_sub is not None:
        # Düz-çizgi en yakını seç → o trafoya GERÇEK yol mesafesi.
        detour = float(cfg.get("road_detour_factor", routing.DEFAULT_DETOUR))
        _, result, _ = routing.route(
            lat, lon, nearest_sub[0], nearest_sub[1], detour=detour
        )
    else:
        reliability = float(cfg.get("grid_reliability", 0.75))
        result = _reliability_to_km(reliability)

    cache.set("grid", result, ttl_days=settings.cache_ttl_osm_days, lat=clat, lon=clon)
    return result
