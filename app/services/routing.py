"""
Ortak yol-rotası servisi — skor, finansal ve simülasyon TEK algoritmadan
aynı mesafeyi türetir. Gerçek OSM sürüş rotası; ağ yok/yol yoksa
düz-çizgi × detour fallback. Disk cache (yuvarlanmış uç noktalar) →
aynı O→D ikinci kez ağ çağırmaz.
"""
from __future__ import annotations

import math
from typing import Optional

import networkx as nx
import osmnx as ox

from app.config import settings
from app.services import cache

# Düz-çizgi → yol tipik oranı (düz arazi). Ağ yoksa fallback çarpanı;
# çağıran ülke/arazi katsayısı geçebilir (country_costs.road_detour_factor).
DEFAULT_DETOUR = 1.3


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(min(1.0, math.sqrt(a)))


def route(
    o_lat: float, o_lon: float, d_lat: float, d_lon: float,
    detour: float = DEFAULT_DETOUR,
) -> tuple[Optional[list[list[float]]], float, str]:
    """O→D yol rotası.

    Döner: ``(coords[[lon,lat],...] | None, km, method)``
      method = "road"     → OSM yol ağı (gerçek güzergâh)
             = "fallback" → düz-çizgi × detour (ağ/yol yok)
             = "trivial"  → < 50 m
    Disk-cached: aynı yuvarlanmış (O,D,detour) tekrar ağ çağırmaz.
    """
    straight_m = haversine_m(o_lat, o_lon, d_lat, d_lon)
    if straight_m < 50:
        return None, straight_m / 1000.0, "trivial"

    ck = {
        "oa": round(o_lat, 4), "ob": round(o_lon, 4),
        "da": round(d_lat, 4), "db": round(d_lon, 4),
        "f": round(detour, 3),
    }
    cached = cache.get("route", **ck)
    if cached is not None:
        return cached["coords"], cached["km"], cached["method"]

    coords: Optional[list[list[float]]] = None
    try:
        mid = ((o_lat + d_lat) / 2, (o_lon + d_lon) / 2)
        # graph_from_point dist = bbox yarı-genişliği; iki ucu da kapsamalı
        dist = int(min(40_000, straight_m * 0.65 + 3_500))
        G = ox.graph_from_point(mid, dist=dist, network_type="drive")
        o = ox.distance.nearest_nodes(G, o_lon, o_lat)
        d = ox.distance.nearest_nodes(G, d_lon, d_lat)
        if o == d:
            raise ValueError("origin == destination node")
        path = nx.shortest_path(G, o, d, weight="length")
        if len(path) < 2:
            raise ValueError("degenerate path")
        length_m = nx.shortest_path_length(G, o, d, weight="length")
        n0, nL = G.nodes[path[0]], G.nodes[path[-1]]
        connector_m = (
            haversine_m(o_lat, o_lon, n0["y"], n0["x"])
            + haversine_m(d_lat, d_lon, nL["y"], nL["x"])
        )
        coords = (
            [[o_lon, o_lat]]
            + [[float(G.nodes[n]["x"]), float(G.nodes[n]["y"])] for n in path]
            + [[d_lon, d_lat]]
        )
        km = (length_m + connector_m) / 1000.0
        method = "road"
    except Exception:
        coords = None
        km = (straight_m / 1000.0) * detour
        method = "fallback"

    cache.set(
        "route", {"coords": coords, "km": km, "method": method},
        ttl_days=settings.cache_ttl_osm_days, **ck,
    )
    return coords, km, method
