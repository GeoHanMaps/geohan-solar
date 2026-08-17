#!/usr/bin/env python3
"""Off-VPS OSM bake aracı — yasak vektörleri (WDPA + askeri) + trafoları
bir kez süzüp GeoPackage'a yazar. `tools/load_baked.py` bunu PostGIS'e basar.

NEDEN ayrı araç + neden Overpass: overpass-api.de yalnız **prod VPS IP'sini**
(178.104.69.28) blokladı; operatörün (banlı olmayan) makinesinden Overpass
çalışır. Bu araç o makinede çalışır → veriyi alır → küçük GeoPackage üretir →
VPS'e sadece o dosya gider. Böylece çalışma anında VPS Overpass'a HİÇ çıkmaz
(ban-bağımsız) ve veri kaynağı/sınıflaması bugünküyle BİREBİR aynı kalır
(`app.services.legal` + `app.services.grid` sabitleri tek kaynak).

Kullanım:
    python tools/bake_osm.py --region turkey --out data/baked/turkey.gpkg
    python tools/bake_osm.py --bbox 32.0 37.5 33.5 38.5 --out data/baked/konya.gpkg
    python tools/bake_osm.py --region middle-east --cell 0.5 --sleep 2

Çıktı GeoPackage katmanları (PostGIS şemasıyla uyumlu, bkz 0004_spatial):
    forbidden_vectors(kind, reason, country_code, block_type, geometry)
    substations(kv, name, geometry)
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import geopandas as gpd
import osmnx as ox
from shapely.geometry import MultiPolygon, Point
from shapely.ops import unary_union

# Repo kökünü import yoluna ekle (araç repo dışından da çağrılabilsin).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.grid import _parse_voltage_kv          # noqa: E402
from app.services.legal import (                          # noqa: E402
    _MIL_HARD, _WDPA_HARD_IUCN, _norm_iucn,
)

try:
    from osmnx._errors import InsufficientResponseError
except Exception:                                          # pragma: no cover
    class InsufficientResponseError(Exception):
        pass


# Önceden tanımlı bölge bbox'ları (minlon, minlat, maxlon, maxlat).
REGIONS: dict[str, tuple[float, float, float, float]] = {
    "turkey":      (25.5, 35.8, 44.9, 42.2),
    "middle-east": (34.0, 12.0, 60.0, 42.5),
    "europe":      (-11.0, 34.0, 40.0, 60.5),
}

# Overpass alan limitine uyan güvenli hücre boyu (°). ~0.5° ≈ ~2.500 km²
# (osmnx varsayılan max_query_area_size) altında → tek alt-sorgu, ban riski yok.
DEFAULT_CELL_DEG = 0.5


def _iter_cells(bbox: tuple[float, float, float, float], cell: float):
    minlon, minlat, maxlon, maxlat = bbox
    nx = max(1, math.ceil((maxlon - minlon) / cell))
    ny = max(1, math.ceil((maxlat - minlat) / cell))
    for j in range(ny):
        for i in range(nx):
            yield (
                minlon + i * cell,
                minlat + j * cell,
                min(minlon + (i + 1) * cell, maxlon),
                min(minlat + (j + 1) * cell, maxlat),
            )


def _safe_name(val) -> str | None:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = str(val).strip()
    return s or None


def _to_multipolygon(geom):
    """Polygon/MultiPolygon'u MultiPolygon'a normalize eder; değilse None."""
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Polygon":
        return MultiPolygon([geom])
    if geom.geom_type == "MultiPolygon":
        return geom
    return None


def _fetch_forbidden_cell(bbox) -> list[dict]:
    """Tek hücre: hard WDPA + hard askeri poligonlar. constraints._osm_forbidden
    ile AYNI filtre/sınıflama/reason metni (drift yok)."""
    try:
        gdf = ox.features_from_bbox(
            bbox, tags={"boundary": ["protected_area"], "military": True})
    except InsufficientResponseError:
        return []

    out: list[dict] = []
    for _, row in gdf.iterrows():
        mp = _to_multipolygon(row.geometry if row.geometry is None
                              or row.geometry.is_valid
                              else row.geometry.buffer(0))
        if mp is None:
            continue

        boundary = row.get("boundary")
        mil = row.get("military")
        if isinstance(mil, float) and math.isnan(mil):
            mil = None

        if boundary == "protected_area":
            iucn = _norm_iucn(row.get("protect_class") or row.get("iucn_level"))
            if iucn not in _WDPA_HARD_IUCN:
                continue
            name = _safe_name(row.get("name")) or "korunan alan"
            kind = "wdpa"
            reason = f"WDPA korunan alan '{name}' (IUCN {iucn}) — kesin yasak"
        elif mil in _MIL_HARD:
            name = _safe_name(row.get("name"))
            suffix = f", {name}" if name else ""
            kind = "military"
            reason = f"Askeri bölge ({mil}{suffix}) — kesin yasak"
        else:
            continue

        mp = mp.simplify(0.0003, preserve_topology=True)   # ~30 m
        if mp.is_empty:
            continue
        out.append({"kind": kind, "reason": reason, "country_code": None,
                    "block_type": "hard", "geometry": _to_multipolygon(mp)})
    return out


def _fetch_substations_cell(bbox) -> list[dict]:
    """Tek hücre: power=substation noktaları. grid.substations_in_bbox şekli."""
    try:
        gdf = ox.features_from_bbox(bbox, tags={"power": ["substation"]})
    except InsufficientResponseError:
        return []

    has_voltage = "voltage" in gdf.columns
    out: list[dict] = []
    for _, row in gdf.iterrows():
        g = row.geometry
        if g is None or g.is_empty:
            continue
        c = g if g.geom_type == "Point" else g.centroid
        kv = _parse_voltage_kv(row["voltage"]) if has_voltage else None
        out.append({"kv": kv, "name": _safe_name(row.get("name")) or "",
                    "geometry": Point(round(c.x, 6), round(c.y, 6))})
    return out


def _dedup_points(rows: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    out: list[dict] = []
    for r in rows:
        key = (round(r["geometry"].x, 5), round(r["geometry"].y, 5))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="OSM yasak/trafo bake → GeoPackage")
    ap.add_argument("--region", choices=sorted(REGIONS))
    ap.add_argument("--bbox", nargs=4, type=float,
                    metavar=("MINLON", "MINLAT", "MAXLON", "MAXLAT"))
    ap.add_argument("--out", required=True, help="çıktı .gpkg yolu")
    ap.add_argument("--cell", type=float, default=DEFAULT_CELL_DEG,
                    help=f"hücre boyu ° (vars. {DEFAULT_CELL_DEG})")
    ap.add_argument("--sleep", type=float, default=1.5,
                    help="hücreler arası bekleme sn (Overpass nezaketi)")
    args = ap.parse_args()

    if args.bbox:
        bbox = tuple(args.bbox)
    elif args.region:
        bbox = REGIONS[args.region]
    else:
        ap.error("--region veya --bbox gerekli")

    cells = list(_iter_cells(bbox, args.cell))
    print(f"[bake] bbox={bbox} cell={args.cell}° → {len(cells)} hücre")

    forbidden: list[dict] = []
    substations: list[dict] = []
    for n, cell in enumerate(cells, 1):
        try:
            forbidden += _fetch_forbidden_cell(cell)
            substations += _fetch_substations_cell(cell)
        except Exception as exc:                           # ağ/timeout — atla, sürdür
            print(f"  ! hücre {n}/{len(cells)} hata: {exc}", file=sys.stderr)
        if n % 10 == 0 or n == len(cells):
            print(f"  {n}/{len(cells)} hücre — yasak={len(forbidden)} "
                  f"trafo={len(substations)}")
        time.sleep(args.sleep)

    substations = _dedup_points(substations)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # GeoPackage'ı baştan oluştur (önceki katmanları temizle).
    if out_path.exists():
        out_path.unlink()

    if forbidden:
        gpd.GeoDataFrame(forbidden, crs="EPSG:4326").to_file(
            out_path, layer="forbidden_vectors", driver="GPKG")
    if substations:
        gpd.GeoDataFrame(substations, crs="EPSG:4326").to_file(
            out_path, layer="substations", driver="GPKG")

    print(f"[bake] yazıldı: {out_path}  "
          f"(yasak={len(forbidden)}, trafo={len(substations)})")
    print("[bake] sonraki adım: python tools/load_baked.py "
          f"--gpkg {out_path} --region {args.region or 'custom'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
