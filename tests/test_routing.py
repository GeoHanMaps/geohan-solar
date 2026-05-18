"""routing.py birim testleri — ağsız (osmnx/cache monkeypatch'li)."""
from __future__ import annotations

import networkx as nx
import pytest

from app.services import routing


@pytest.fixture(autouse=True)
def _no_disk_cache(monkeypatch):
    """Disk cache'i devre dışı bırak (testler izole)."""
    monkeypatch.setattr("app.services.routing.cache.get", lambda *a, **k: None)
    monkeypatch.setattr("app.services.routing.cache.set", lambda *a, **k: None)


def test_trivial_under_50m():
    coords, km, method = routing.route(39.0000, 35.0000, 39.0002, 35.0002)
    assert method == "trivial"
    assert coords is None
    assert km < 0.05


def test_fallback_when_no_network(monkeypatch):
    def _raise(*a, **kw):
        raise ConnectionError("no network")

    monkeypatch.setattr("app.services.routing.ox.graph_from_point", _raise)

    coords, km, method = routing.route(39.0, 35.0, 39.0, 35.20, detour=1.4)
    assert method == "fallback"
    assert coords is None
    straight_km = routing.haversine_m(39.0, 35.0, 39.0, 35.20) / 1000.0
    assert km == pytest.approx(straight_km * 1.4, rel=1e-6)


def test_cache_hit_skips_network(monkeypatch):
    sentinel = {"coords": [[35.0, 39.0]], "km": 7.7, "method": "road"}
    monkeypatch.setattr("app.services.routing.cache.get", lambda *a, **k: sentinel)

    def _boom(*a, **kw):
        raise AssertionError("cache hit olunca ağ çağrılmamalı")

    monkeypatch.setattr("app.services.routing.ox.graph_from_point", _boom)

    coords, km, method = routing.route(39.0, 35.0, 39.5, 35.5)
    assert (coords, km, method) == ([[35.0, 39.0]], 7.7, "road")


def test_road_success(monkeypatch):
    G = nx.MultiDiGraph()
    G.add_node(1, x=35.00, y=39.0)
    G.add_node(2, x=35.01, y=39.0)
    G.add_node(3, x=35.02, y=39.0)
    G.add_edge(1, 2, length=900.0)
    G.add_edge(2, 3, length=900.0)

    monkeypatch.setattr("app.services.routing.ox.graph_from_point",
                        lambda *a, **k: G)
    monkeypatch.setattr(
        "app.services.routing.ox.distance.nearest_nodes",
        lambda g, x, y: 1 if x < 35.005 else 3,
    )

    coords, km, method = routing.route(39.0, 35.00, 39.0, 35.02)
    assert method == "road"
    assert coords[0] == [35.00, 39.0]      # uç nokta (origin) dahil
    assert coords[-1] == [35.02, 39.0]     # uç nokta (dest) dahil
    # 2 kenar × 900 m ≈ 1.8 km (snap konnektörleri ~0)
    assert km == pytest.approx(1.8, abs=0.05)
