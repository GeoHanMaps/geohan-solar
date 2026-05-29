"""
Hourly solar modülü testleri.

PVGIS API çağrıları monkeypatch ile mock'lanır — testler offline çalışır.
"""
import pytest

from app.services import hourly_solar
from app.services.hourly_solar import (
    estimate_hourly_generation,
    get_hourly_profile,
    monthly_hourly_matrix,
)


def _fake_pvgis_response(lat: float, lon: float) -> dict:
    """8760 saatlik sentetik TMY: gündüz 6-18 arası kosinüs benzeri G(h)."""
    hours = []
    days_per_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    for m_idx, days in enumerate(days_per_month, start=1):
        for _day in range(days):
            for h in range(24):
                if 6 <= h <= 18:
                    # 6→18 için bell-shape, ~600 W/m² zirve (öğlen)
                    peak = 600.0
                    ghi_w = peak * max(0.0, 1 - ((h - 12) / 6.0) ** 2)
                else:
                    ghi_w = 0.0
                hours.append({
                    "time(UTC)": f"2020{m_idx:02d}01:{h:02d}00",
                    "G(h)":      ghi_w,
                })
    return {"outputs": {"tmy_hourly": hours}}


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _patch_pvgis(monkeypatch):
    """Tüm testlerde requests.get → sentetik TMY döndür."""
    def _fake_get(url, *args, **kwargs):
        # URL'den lat/lon parse etmeye gerek yok, sentetik veri sabit profil
        return _FakeResp(_fake_pvgis_response(0.0, 0.0))
    monkeypatch.setattr(hourly_solar.requests, "get", _fake_get)


class TestHourlySolar:
    def test_get_hourly_profile_structure(self):
        """Profil doğru yapıyı döndürmeli."""
        profile = get_hourly_profile(37.87, 32.49)
        assert profile["lat"] == 37.87
        assert profile["lon"] == 32.49
        assert len(profile["hourly"]) == 8760
        assert len(profile["monthly_avg"]) == 12
        assert len(profile["monthly_avg"][0]) == 24
        assert profile["annual_ghi_kwh_m2"] > 1000

    def test_hourly_ghi_positive_during_day(self):
        """Gündüz saatlerinde GHI pozitif olmalı."""
        profile = get_hourly_profile(37.87, 32.49)
        june_noon = profile["hourly"][(31 + 28 + 31 + 30 + 31) * 24 + 12]
        assert june_noon["ghi_kwh_m2"] > 0

    def test_monthly_hourly_matrix(self):
        """Matris 12×24 boyutunda olmalı."""
        matrix = monthly_hourly_matrix(37.87, 32.49)
        assert len(matrix) == 12
        assert len(matrix[0]) == 24

    def test_estimate_hourly_generation(self):
        """Saatlik üretim tahmini mantıklı olmalı (PVGIS bağımsız)."""
        ghi = [0.0] * 24
        for h in range(6, 12):
            ghi[h] = 0.5
        gen = estimate_hourly_generation(
            ghi * 365,
            installed_mw=1.0,
            area_ha=2.0,
        )
        assert sum(gen) > 0
        for h in range(0, 6):
            assert gen[h] == 0.0
