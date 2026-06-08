"""Baked katman swap'i: baked-önce → BakedUnavailable'da canlı Overpass fallback.

DB gerektirmez — `app.services.baked` fonksiyonları monkeypatch'lenir; amaç
sorgu doğruluğu değil (o PostGIS entegrasyon işi), kablolama: baked yüklüyse
oradan, değilse eski canlı yola düşülmesi."""
import geopandas as gpd
import pytest
from shapely.geometry import Point
from unittest.mock import patch

from app.services import baked, cache, constraints, grid


@pytest.fixture(autouse=True)
def no_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "_CACHE_DIR", tmp_path)


@pytest.fixture(autouse=True)
def offline_routing(monkeypatch):
    def _raise(*a, **kw):
        raise ConnectionError("no network in tests")
    monkeypatch.setattr("app.services.routing.ox.graph_from_point", _raise)


def _sub_feature(lon, lat, kv=None, name=""):
    return {"type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"kv": kv, "name": name}}


def _gdf_point(lon, lat):
    return gpd.GeoDataFrame([{"geometry": Point(lon, lat)}], crs="EPSG:4326")


# ─── substations_in_bbox ─────────────────────────────────────────────────────

class TestSubstationsBakedFirst:
    def test_uses_baked_when_loaded(self):
        feats = [_sub_feature(32.49, 37.87, kv=154.0, name="Konya")]
        with patch("app.services.baked.substations_in_bbox_db",
                   return_value=feats) as mb, \
             patch("app.services.grid.ox.features_from_bbox") as mox:
            res = grid.substations_in_bbox(32.0, 37.0, 32.5, 37.5)
        assert res["count"] == 1
        assert res["features"] == feats
        mb.assert_called_once()
        mox.assert_not_called()          # baked yüklüyse Overpass'a HİÇ gitme

    def test_falls_back_to_overpass_when_unavailable(self):
        with patch("app.services.baked.substations_in_bbox_db",
                   side_effect=baked.BakedUnavailable("boş")), \
             patch("app.services.grid.ox.features_from_bbox",
                   return_value=_gdf_point(32.49, 37.87)):
            res = grid.substations_in_bbox(32.0, 37.0, 32.5, 37.5)
        assert res["count"] == 1


# ─── nearest_substation_km ───────────────────────────────────────────────────

class TestNearestBakedFirst:
    def test_uses_baked_knn(self):
        with patch("app.services.baked.nearest_substation_db",
                   return_value=(37.8746, 32.4932)) as mb, \
             patch("app.services.grid.ox.features_from_point") as mox:
            d = grid.nearest_substation_km(37.8746, 32.4932)
        assert d < 1.0                   # neredeyse aynı nokta
        mb.assert_called_once()
        mox.assert_not_called()

    def test_falls_back_when_unavailable(self):
        with patch("app.services.baked.nearest_substation_db",
                   side_effect=baked.BakedUnavailable("boş")), \
             patch("app.services.grid.ox.features_from_point",
                   return_value=_gdf_point(32.49, 37.87)):
            d = grid.nearest_substation_km(37.87, 32.49)
        assert isinstance(d, float)


# ─── constraints._osm_forbidden_source ───────────────────────────────────────

class TestForbiddenBakedFirst:
    _feat = {"type": "Feature",
             "geometry": {"type": "MultiPolygon", "coordinates": []},
             "properties": {"kind": "wdpa", "reason": "x", "block_type": "hard"}}

    def test_uses_baked_when_loaded(self):
        with patch("app.services.baked.forbidden_vectors_in_bbox",
                   return_value=[self._feat]) as mb, \
             patch("app.services.constraints._osm_forbidden") as mlive:
            out = constraints._osm_forbidden_source(32.0, 37.0, 32.5, 37.5, "TR")
        assert out == [self._feat]
        mb.assert_called_once()
        mlive.assert_not_called()

    def test_falls_back_to_live_when_unavailable(self):
        with patch("app.services.baked.forbidden_vectors_in_bbox",
                   side_effect=baked.BakedUnavailable("boş")), \
             patch("app.services.constraints._osm_forbidden",
                   return_value=[self._feat]) as mlive:
            out = constraints._osm_forbidden_source(32.0, 37.0, 32.5, 37.5, "TR")
        assert out == [self._feat]
        mlive.assert_called_once()
