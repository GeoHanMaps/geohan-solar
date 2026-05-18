"""
Sprint 14 — viewport yasak-bölge maske servisi + endpoint testleri.

GEE (`_terrain_raster`) ve OSM (`ox.features_from_bbox`) mock'lanır;
ağ/GEE kurulmaz. legal.py sınıflama sabitleri paylaşıldığı için maske,
analiz-skoruyla aynı yasak tanımını kullanır (drift testi dahil).
"""

import sys
import types

import numpy as np
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

# ee stub (test_maps.py ile aynı pattern — import zinciri ee çeker)
ee_stub = types.ModuleType("ee")
ee_stub.Initialize = lambda **kw: None
ee_stub.Number = lambda x: type("N", (), {"getInfo": lambda self: x})()
sys.modules.setdefault("ee", ee_stub)


# ─── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    from app.main import app
    return TestClient(app)


@pytest.fixture
def auth_headers():
    from app.auth import create_access_token
    from app.config import settings
    token = create_access_token(sub=settings.api_username)
    return {"Authorization": f"Bearer {token}"}


def _osm_gdf():
    """Hard WDPA + soft WDPA + hard askeri + nokta WDPA içeren GeoDataFrame."""
    import geopandas as gpd
    from shapely.geometry import Point, Polygon

    def sq(x, y, d=0.05):
        return Polygon([(x, y), (x + d, y), (x + d, y + d), (x, y + d)])

    rows = [
        # hard WDPA (protect_class 1a → IUCN Ia)
        {"boundary": "protected_area", "military": np.nan,
         "protect_class": "1a", "iucn_level": np.nan, "name": "Milli Park",
         "geometry": sq(30.10, 36.10)},
        # soft WDPA (protect_class 5 → IUCN V) → maskeye GİRMEZ
        {"boundary": "protected_area", "military": np.nan,
         "protect_class": "5", "iucn_level": np.nan, "name": "Peyzaj",
         "geometry": sq(30.20, 36.20)},
        # hard askeri (airfield ∈ _MIL_HARD)
        {"boundary": np.nan, "military": "airfield",
         "protect_class": np.nan, "iucn_level": np.nan, "name": "Hava Üssü",
         "geometry": sq(30.30, 36.30)},
        # nokta geometri → poligon değil, maskeye GİRMEZ
        {"boundary": "protected_area", "military": np.nan,
         "protect_class": "1a", "iucn_level": np.nan, "name": "Nokta",
         "geometry": Point(30.40, 36.40)},
    ]
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def _terrain_arrays():
    """6×6 lc/slope: 80(su) 50(yapı) 40(tarım) 30(çayır) blokları + dik şev."""
    lc = np.full((6, 6), 30, dtype=int)
    lc[0:3, 0:3] = 80          # su — global hard
    lc[0:3, 3:6] = 50          # yapılaşmış — evrensel hard
    lc[3:6, 0:3] = 40          # tarım — TR forbidden_lc
    slope = np.full((6, 6), 2.0)
    slope[4:6, 3:6] = 20.0     # ~%36 eğim > TR %15
    return slope, np.zeros((6, 6)), lc


# ─── Servis: forbidden_mask_in_bbox ──────────────────────────────────────────

class TestForbiddenMaskService:
    def _call(self, **kw):
        from app.services import constraints
        with (
            patch("app.services.constraints.cache.get", return_value=None),
            patch("app.services.constraints.cache.set"),
            patch("app.services.constraints._terrain_raster",
                  return_value=_terrain_arrays()),
            patch("app.services.constraints.ox.features_from_bbox",
                  return_value=_osm_gdf()),
        ):
            return constraints.forbidden_mask_in_bbox(
                30.0, 36.0, 30.6, 36.6, kw.get("cc", "TR"))

    def test_capped_skips_sources(self):
        from app.services import constraints
        with (
            patch("app.services.constraints._terrain_raster",
                  side_effect=AssertionError("kaynak çağrılmamalı")),
            patch("app.services.constraints.ox.features_from_bbox",
                  side_effect=AssertionError("kaynak çağrılmamalı")),
        ):
            res = constraints.forbidden_mask_in_bbox(0, 0, 40, 40, "TR")
        assert res["capped"] is True
        assert res["count"] == 0 and res["features"] == []

    def test_all_block_type_hard(self):
        res = self._call()
        assert res["capped"] is False and res["partial"] is False
        assert set(res["sources"]) == {"terrain", "osm"}
        assert res["count"] >= 5
        for f in res["features"]:
            assert f["properties"]["block_type"] == "hard"
            assert f["properties"]["reason"]
            assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")

    def test_terrain_kinds_present(self):
        res = self._call()
        kinds = {f["properties"]["kind"] for f in res["features"]}
        assert {"lc", "slope"} <= kinds

    def test_country_forbidden_lc_included(self):
        """TR'de LC40 (tarım) yasak → maskede 'Tarım' gerekçeli feature olmalı."""
        res = self._call(cc="TR")
        reasons = " ".join(f["properties"]["reason"] for f in res["features"])
        assert "Tarım" in reasons

    def test_osm_hard_in_soft_out(self):
        res = self._call()
        kinds = [f["properties"]["kind"] for f in res["features"]]
        reasons = " ".join(f["properties"]["reason"] for f in res["features"])
        assert "wdpa" in kinds and "military" in kinds
        assert "Milli Park" in reasons          # hard WDPA içerde
        assert "Hava Üssü" in reasons           # hard askeri içerde
        assert "Peyzaj" not in reasons          # soft WDPA dışarıda

    def test_gee_failure_graceful_partial(self):
        from app.services import constraints
        with (
            patch("app.services.constraints.cache.get", return_value=None),
            patch("app.services.constraints.cache.set"),
            patch("app.services.constraints._terrain_raster",
                  side_effect=RuntimeError("GEE yok")),
            patch("app.services.constraints.ox.features_from_bbox",
                  return_value=_osm_gdf()),
        ):
            res = constraints.forbidden_mask_in_bbox(30.0, 36.0, 30.6, 36.6, "TR")
        assert res["partial"] is True
        assert res["sources"] == ["osm"]
        assert res["count"] >= 1   # OSM yine maske üretir

    def test_osm_failure_graceful_partial(self):
        from app.services import constraints
        with (
            patch("app.services.constraints.cache.get", return_value=None),
            patch("app.services.constraints.cache.set"),
            patch("app.services.constraints._terrain_raster",
                  return_value=_terrain_arrays()),
            patch("app.services.constraints.ox.features_from_bbox",
                  side_effect=RuntimeError("Overpass yok")),
        ):
            res = constraints.forbidden_mask_in_bbox(30.0, 36.0, 30.6, 36.6, "TR")
        assert res["partial"] is True
        assert res["sources"] == ["terrain"]

    def test_snap_bbox_grid(self):
        from app.services.constraints import _snap_bbox
        assert _snap_bbox(30.013, 36.071, 30.099, 36.101) == (30.0, 36.05,
                                                              30.1, 36.15)


# ─── Endpoint: GET /api/v1/constraints/mask ──────────────────────────────────

class TestConstraintMaskEndpoint:
    def test_requires_auth(self, client):
        r = client.get("/api/v1/constraints/mask?bbox=30,36,30.2,36.2")
        assert r.status_code == 401

    def test_bad_bbox_422(self, client, auth_headers):
        r = client.get("/api/v1/constraints/mask?bbox=1,2,3",
                        headers=auth_headers)
        assert r.status_code == 422

    def test_large_bbox_capped(self, client, auth_headers):
        r = client.get("/api/v1/constraints/mask?bbox=0,0,40,40&country=TR",
                        headers=auth_headers)
        assert r.status_code == 200
        body = r.json()
        assert body["capped"] is True
        assert body["count"] == 0 and body["features"] == []

    def test_returns_mask_features(self, client, auth_headers):
        with (
            patch("app.services.constraints.cache.get", return_value=None),
            patch("app.services.constraints.cache.set"),
            patch("app.services.constraints._terrain_raster",
                  return_value=_terrain_arrays()),
            patch("app.services.constraints.ox.features_from_bbox",
                  return_value=_osm_gdf()),
        ):
            r = client.get(
                "/api/v1/constraints/mask?bbox=30,36,30.6,36.6&country=TR",
                headers=auth_headers)
        assert r.status_code == 200
        body = r.json()
        assert body["type"] == "FeatureCollection"
        assert body["capped"] is False and body["partial"] is False
        assert body["count"] >= 5
        kinds = {f["properties"]["kind"] for f in body["features"]}
        assert {"lc", "slope", "wdpa", "military"} <= kinds
