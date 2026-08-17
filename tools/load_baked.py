#!/usr/bin/env python3
"""bake_osm.py'nin ürettiği GeoPackage'ı PostGIS'e yükler (`forbidden_vectors`,
`substations`) ve `baked_meta`'yı günceller.

DATABASE_URL'i app.config'ten okur (app.db.get_engine) → uygulamayla aynı
bağlantı. GeoAlchemy2 gerekmez: geometriler WKT → ST_GeomFromText ile batched
INSERT edilir. Tek tek bağımsız → operatör makinesinde de, VPS'te de çalışır.

Kullanım:
    # tam yeniden kur (tek birleşik gpkg veya ilk bölge):
    python tools/load_baked.py --gpkg data/baked/turkey.gpkg --region turkey --truncate
    # ek bölge ekle (truncate'siz):
    python tools/load_baked.py --gpkg data/baked/middle-east.gpkg --region middle-east

Çoklu bölge: her bölgeyi ayrı gpkg'a bake et; ilkini --truncate ile, kalanları
truncate'siz yükle.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import get_engine                              # noqa: E402

_BATCH = 500


def _read_layer(gpkg: Path, layer: str) -> gpd.GeoDataFrame | None:
    try:
        gdf = gpd.read_file(gpkg, layer=layer)
    except Exception:
        return None
    if gdf.empty:
        return None
    return gdf.to_crs("EPSG:4326")


def _load_forbidden(conn, gdf: gpd.GeoDataFrame) -> int:
    sql = text(
        """
        INSERT INTO forbidden_vectors (kind, reason, country_code, block_type, geom)
        VALUES (:kind, :reason, :cc, :block_type,
                ST_Multi(ST_GeomFromText(:wkt, 4326)))
        """
    )
    rows, n = [], 0
    for _, r in gdf.iterrows():
        if r.geometry is None or r.geometry.is_empty:
            continue
        cc = r.get("country_code")
        rows.append({
            "kind": r.get("kind"), "reason": r.get("reason"),
            "cc": (str(cc).upper() if cc not in (None, "") else None),
            "block_type": r.get("block_type") or "hard",
            "wkt": r.geometry.wkt,
        })
        if len(rows) >= _BATCH:
            conn.execute(sql, rows); n += len(rows); rows = []
    if rows:
        conn.execute(sql, rows); n += len(rows)
    return n


def _load_substations(conn, gdf: gpd.GeoDataFrame) -> int:
    sql = text(
        """
        INSERT INTO substations (kv, name, geom)
        VALUES (:kv, :name, ST_GeomFromText(:wkt, 4326))
        """
    )
    rows, n = [], 0
    for _, r in gdf.iterrows():
        if r.geometry is None or r.geometry.is_empty:
            continue
        kv = r.get("kv")
        rows.append({
            "kv": (float(kv) if kv is not None and str(kv) != "nan" else None),
            "name": str(r.get("name") or ""),
            "wkt": r.geometry.wkt,
        })
        if len(rows) >= _BATCH:
            conn.execute(sql, rows); n += len(rows); rows = []
    if rows:
        conn.execute(sql, rows); n += len(rows)
    return n


def _touch_meta(conn, layer: str, region: str) -> None:
    conn.execute(text(
        """
        INSERT INTO baked_meta (layer, region, source_date, refreshed_at)
        VALUES (:layer, :region, CURRENT_DATE, now())
        ON CONFLICT (layer, region)
        DO UPDATE SET source_date = CURRENT_DATE, refreshed_at = now()
        """
    ), {"layer": layer, "region": region})


def main() -> int:
    ap = argparse.ArgumentParser(description="GeoPackage → PostGIS yükleyici")
    ap.add_argument("--gpkg", required=True, type=Path)
    ap.add_argument("--region", required=True, help="baked_meta etiketi")
    ap.add_argument("--truncate", action="store_true",
                    help="yüklemeden önce tabloları temizle (tam yeniden kur)")
    args = ap.parse_args()

    if not args.gpkg.exists():
        ap.error(f"GeoPackage yok: {args.gpkg}")

    forbidden = _read_layer(args.gpkg, "forbidden_vectors")
    substations = _read_layer(args.gpkg, "substations")

    engine = get_engine()
    with engine.begin() as conn:
        if args.truncate:
            conn.execute(text("TRUNCATE forbidden_vectors RESTART IDENTITY"))
            conn.execute(text("TRUNCATE substations RESTART IDENTITY"))
            print("[load] tablolar temizlendi (--truncate)")

        nf = _load_forbidden(conn, forbidden) if forbidden is not None else 0
        ns = _load_substations(conn, substations) if substations is not None else 0

        _touch_meta(conn, "forbidden_vectors", args.region)
        _touch_meta(conn, "substations", args.region)

    print(f"[load] yüklendi: yasak={nf}, trafo={ns}  (region={args.region})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
