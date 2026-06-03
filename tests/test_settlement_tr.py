"""
Türkiye saatlik mahsuplaşma modülü testleri.

settlement_tr → hourly_solar → PVGIS API'sini çağırır. Test ortamında
PVGIS network çağrısını monkeypatch ile sentetik veriye yönlendiriyoruz.
"""
import pytest

from app.services import hourly_solar
from app.services.settlement_tr import (
    calculate_settlement,
    check_capacity_limit,
    summarize_daily,
)


def _fake_pvgis_response(*_args, **_kwargs):
    """test_hourly_solar.py ile aynı sentetik 8760 profil."""
    hours = []
    days_per_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    for m_idx, days in enumerate(days_per_month, start=1):
        for _day in range(days):
            for h in range(24):
                if 6 <= h <= 18:
                    ghi_w = 600.0 * max(0.0, 1 - ((h - 12) / 6.0) ** 2)
                else:
                    ghi_w = 0.0
                hours.append({
                    "time(UTC)": f"2020{m_idx:02d}01:{h:02d}00",
                    "G(h)":      ghi_w,
                })

    class _R:
        def raise_for_status(self): return None
        def json(self): return {"outputs": {"tmy_hourly": hours}}
    return _R()


@pytest.fixture(autouse=True)
def _patch_pvgis(monkeypatch):
    monkeypatch.setattr(hourly_solar.requests, "get", _fake_pvgis_response)


class TestSettlementTR:
    def test_calculate_settlement_structure(self):
        """Settlement doğru yapıyı döndürmeli."""
        result = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=1.0,
            area_ha=2.0,
            annual_consumption_mwh=2000,
            consumption_profile="industrial",
        )
        assert result["country"] == "TR"
        assert len(result["hourly"]) == 8760
        assert result["annual_ghi_kwh_m2"] > 1000
        assert result["total_generation_mwh"] > 0
        assert result["total_consumption_mwh"] > 0
        assert "capacity_limit_check" in result

    def test_self_consumption_savings_positive(self):
        """Öz-tüketim tasarrufu pozitif ve doğru kalemlere ayrılmalı."""
        result = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=2.0,
            area_ha=4.0,
            annual_consumption_mwh=3000,
            consumption_profile="industrial",
        )
        # Santralin gerçek değeri = kaçınılan fatura → pozitif olmalı
        assert result["annual_savings_tl"] > 0
        assert result["annual_savings_usd"] > 0
        # Solarsız tam fatura = tasarruf + kalan şebeke faturası
        assert result["baseline_cost_tl"] == pytest.approx(
            result["annual_savings_tl"] + result["annual_grid_cost_tl"], rel=1e-3
        )
        # Saatlik tasarruf = min(üretim, tüketim) × PTF × perakende çarpan
        from app.services.settlement_tr import _GRID_BUY_MULTIPLIER
        expected = sum(
            h["self_consumed_mwh"] * h["ptf_tl_per_mwh"] * _GRID_BUY_MULTIPLIER
            for h in result["hourly"]
        )
        assert sum(h["savings_tl"] for h in result["hourly"]) == pytest.approx(
            expected, rel=1e-3
        )

    def test_tariff_breakdown_sums_to_savings(self):
        """Fatura kalemleri (enerji + dağıtım/fon + KDV) toplam tasarrufa eşit;
        KDV ayrı görünür."""
        result = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=2.0,
            area_ha=4.0,
            annual_consumption_mwh=3000,
            consumption_profile="industrial",
        )
        b = result["tariff_breakdown"]
        assert b["kdv_tl"] > 0  # KDV açıkça gösteriliyor
        assert (
            b["enerji_bedeli_tl"] + b["dagitim_ve_fonlar_tl"] + b["kdv_tl"]
        ) == pytest.approx(result["annual_savings_tl"], rel=1e-2)

    def test_excess_energy_zero_revenue(self):
        """Fazla enerji geliri sıfır olmalı (YEKDEM'e bedelsiz)."""
        result = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=5.0,  # büyük kurulum
            area_ha=10.0,
            annual_consumption_mwh=500,  # az tüketim
            consumption_profile="residential",
        )
        # Fazla enerji varsa gelir 0 olmalı
        if result["excess_energy_mwh"] > 0:
            assert result["annual_revenue_tl"] == 0

    def test_different_profiles(self):
        """Farklı tüketim profilleri farklı sonuç vermeli."""
        r1 = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=1.0,
            area_ha=2.0,
            annual_consumption_mwh=2000,
            consumption_profile="industrial",
        )
        r2 = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=1.0,
            area_ha=2.0,
            annual_consumption_mwh=2000,
            consumption_profile="hotel",
        )
        # Farklı profiller → farklı self-consumption
        assert r1["self_consumption_pct"] != r2["self_consumption_pct"]

    def test_capacity_limit_within(self):
        """2x tavanı içinde olan kurulum."""
        result = check_capacity_limit(
            annual_generation_mwh=1000,
            annual_consumption_mwh=1000,  # 2× tavan = 2000
        )
        assert result["within_limit"] is True
        assert result["excess_mwh"] == 0

    def test_capacity_limit_exceeded(self):
        """2x tavanı aşan kurulum."""
        result = check_capacity_limit(
            annual_generation_mwh=3000,
            annual_consumption_mwh=1000,  # 2× tavan = 2000
        )
        assert result["within_limit"] is False
        assert result["excess_mwh"] == 1000

    def test_summarize_daily(self):
        """Günlük özet düzgün çalışmalı."""
        result = calculate_settlement(
            lat=37.87, lon=32.49,
            installed_mw=1.0,
            area_ha=2.0,
            annual_consumption_mwh=2000,
            consumption_profile="school",
        )
        summary = summarize_daily(result["hourly"], day=0)
        assert summary["day"] == 0
        assert summary["generation_mwh"] > 0 or summary["consumption_mwh"] > 0
