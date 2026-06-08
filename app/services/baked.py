"""Baked (PostGIS) yasaklı/altyapı katman sorguları — Faz 1.

Çalışma anında canlı Overpass yerine, off-VPS süzülüp PostGIS'e yazılmış
veriyi sunar (`tools/bake_osm.py` → `tools/load_baked.py` ile dolar). Döndüğü
GeoJSON Feature şekilleri, yer aldığı eski canlı yollarla **birebir aynıdır**:

  - forbidden_vectors_in_bbox → constraints._osm_forbidden ile aynı
    (properties: {kind, reason, block_type})
  - substations_in_bbox_db   → grid.substations_in_bbox feature'ı ile aynı
    (properties: {kv, name})

GeoAlchemy2 yok — ham `sqlalchemy.text` + ST_ fonksiyonları. DB yok/erişilemez
ya da katman hiç yüklenmemişse çağıran **canlı Overpass'a fallback** yapabilsin
diye `BakedUnavailable` fırlatılır; bbox içinde sonuç olmaması (boş liste)
hatayı DEĞİL, geçerli "burada yasak/trafo yok" cevabını ifade eder.
"""
from __future__ import annotations

import json

from sqlalchemy import text

from app.db import get_engine


class BakedUnavailable(Exception):
    """Baked katman yok (DB kapalı / tablo hiç yüklenmemiş) → fallback gerek."""


def _engine():
    try:
        return get_engine()
    except Exception as exc:                       # DATABASE_URL yok vb.
        raise BakedUnavailable(str(exc)) from exc


def _has_rows(table: str) -> bool:
    """Tabloda en az bir satır var mı (katman yüklendi mi). Cheap LIMIT 1."""
    try:
        with _engine().connect() as conn:
            row = conn.execute(
                text(f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608 (sabit ad)
            ).first()
        return row is not None
    except BakedUnavailable:
        raise
    except Exception as exc:                       # tablo yok / bağlantı hatası
        raise BakedUnavailable(str(exc)) from exc


# ─── YASAK VEKTÖRLER (WDPA + askeri) ─────────────────────────────────────────

def forbidden_vectors_in_bbox(minlon: float, minlat: float,
                              maxlon: float, maxlat: float,
                              country_code: str = "DEFAULT") -> list[dict]:
    """bbox'la kesişen baked yasak poligonları (GeoJSON Feature listesi).

    Global satırlar (country_code IS NULL — örn. WDPA) her ülkede görünür;
    ülkeye özgü satırlar yalnız eşleşen ``country_code`` için döner. Katman
    hiç yüklenmemişse ``BakedUnavailable`` (çağıran Overpass'a düşer).
    """
    if not _has_rows("forbidden_vectors"):
        raise BakedUnavailable("forbidden_vectors boş")

    cc = (country_code or "DEFAULT").upper()
    sql = text(
        """
        SELECT kind, reason, block_type, ST_AsGeoJSON(geom) AS gj
        FROM forbidden_vectors
        WHERE geom && ST_MakeEnvelope(:minlon, :minlat, :maxlon, :maxlat, 4326)
          AND ST_Intersects(
                geom,
                ST_MakeEnvelope(:minlon, :minlat, :maxlon, :maxlat, 4326))
          AND (country_code IS NULL OR country_code = :cc)
        """
    )
    with _engine().connect() as conn:
        rows = conn.execute(sql, {
            "minlon": minlon, "minlat": minlat,
            "maxlon": maxlon, "maxlat": maxlat, "cc": cc,
        }).all()

    feats: list[dict] = []
    for kind, reason, block_type, gj in rows:
        feats.append({
            "type": "Feature",
            "geometry": json.loads(gj),
            "properties": {"kind": kind, "reason": reason,
                           "block_type": block_type or "hard"},
        })
    return feats


# ─── TRAFOLAR (keşif katmanı) ────────────────────────────────────────────────

def substations_in_bbox_db(minlon: float, minlat: float,
                           maxlon: float, maxlat: float) -> list[dict]:
    """bbox içindeki baked trafo noktaları (grid.substations_in_bbox şekli)."""
    if not _has_rows("substations"):
        raise BakedUnavailable("substations boş")

    sql = text(
        """
        SELECT kv, name, ST_X(geom) AS lon, ST_Y(geom) AS lat
        FROM substations
        WHERE geom && ST_MakeEnvelope(:minlon, :minlat, :maxlon, :maxlat, 4326)
        """
    )
    with _engine().connect() as conn:
        rows = conn.execute(sql, {
            "minlon": minlon, "minlat": minlat,
            "maxlon": maxlon, "maxlat": maxlat,
        }).all()

    feats: list[dict] = []
    for kv, name, lon, lat in rows:
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point",
                         "coordinates": [round(lon, 6), round(lat, 6)]},
            "properties": {"kv": kv, "name": str(name or "")},
        })
    return feats


def nearest_substation_db(lat: float, lon: float,
                          min_kv: float = 0.0,
                          search_radius_m: int = 100_000
                          ) -> tuple[float, float] | None:
    """En yakın uygun trafonun (lat, lon)'u — yoksa None.

    grid.nearest_substation_km'in 100 km Overpass sorgusunun yerine geçer:
    PostGIS KNN (`<->`) + gerçek-metre yarıçap (geography) + kV filtresi.
    kV filtresi eski davranışla aynı: voltajı bilinmeyen (NULL) trafo elenmez,
    yalnız ``kv < min_kv`` olanlar elenir. Çağıran sonra routing.route uygular.
    """
    if not _has_rows("substations"):
        raise BakedUnavailable("substations boş")

    sql = text(
        """
        SELECT ST_Y(geom) AS lat, ST_X(geom) AS lon
        FROM substations
        WHERE ST_DWithin(
                geom::geography,
                ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography,
                :radius)
          AND (:min_kv <= 0 OR kv IS NULL OR kv >= :min_kv)
        ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
        LIMIT 1
        """
    )
    with _engine().connect() as conn:
        row = conn.execute(sql, {
            "lat": lat, "lon": lon,
            "radius": float(search_radius_m), "min_kv": float(min_kv),
        }).first()

    if row is None:
        return None
    return (float(row[0]), float(row[1]))
