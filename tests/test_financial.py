import pytest
from unittest.mock import patch, MagicMock
from app.services import financial


class TestGetUsdTl:
    def test_returns_float_on_success(self):
        xml_body = b"""<?xml version="1.0"?>
        <Tarih_Date>
          <Currency Kod="USD">
            <ForexSelling>38,50</ForexSelling>
          </Currency>
        </Tarih_Date>"""
        mock_resp = MagicMock()
        mock_resp.content = xml_body
        with patch("app.services.financial.requests.get", return_value=mock_resp):
            rate = financial.get_usd_tl()
        assert rate == pytest.approx(38.50)

    def test_fallback_on_network_error(self):
        with patch("app.services.financial.requests.get", side_effect=Exception("timeout")):
            rate = financial.get_usd_tl()
        assert rate == 38.0

    def test_fallback_on_malformed_xml(self):
        mock_resp = MagicMock()
        mock_resp.content = b"not xml"
        with patch("app.services.financial.requests.get", return_value=mock_resp):
            rate = financial.get_usd_tl()
        assert rate == 38.0


class TestCalculate:
    @pytest.fixture(autouse=True)
    def mock_tcmb(self):
        with patch("app.services.financial.get_usd_tl", return_value=38.0):
            yield

    @pytest.fixture(autouse=True)
    def mock_pvgis(self, monkeypatch):
        """TR saatlik mahsuplaşma testleri PVGIS'i çağırır — sentetik veriyle çevir."""
        from app.services import hourly_solar

        hours = []
        days_per_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        for m_idx, days in enumerate(days_per_month, start=1):
            for _day in range(days):
                for h in range(24):
                    ghi_w = 600.0 * max(0.0, 1 - ((h - 12) / 6.0) ** 2) if 6 <= h <= 18 else 0.0
                    hours.append({"time(UTC)": f"2020{m_idx:02d}01:{h:02d}00", "G(h)": ghi_w})

        class _R:
            def raise_for_status(self): return None
            def json(self): return {"outputs": {"tmy_hourly": hours}}

        monkeypatch.setattr(hourly_solar.requests, "get", lambda *_a, **_k: _R())

    def test_basic_output_keys(self):
        result = financial.calculate(total_mw=10.0, annual_gwh=18.0)
        assert {"usd_tl", "total_investment_usd", "total_investment_tl",
                "annual_revenue_tl", "payback_years"}.issubset(result.keys())

    def test_investment_scales_with_mw(self):
        r1 = financial.calculate(total_mw=10.0, annual_gwh=18.0)
        r2 = financial.calculate(total_mw=20.0, annual_gwh=36.0)
        assert r2["total_investment_usd"] == pytest.approx(r1["total_investment_usd"] * 2)

    def test_revenue_scales_with_gwh(self):
        r1 = financial.calculate(total_mw=10.0, annual_gwh=18.0)
        r2 = financial.calculate(total_mw=10.0, annual_gwh=36.0)
        assert r2["annual_revenue_tl"] == pytest.approx(r1["annual_revenue_tl"] * 2)

    def test_payback_positive(self):
        result = financial.calculate(total_mw=10.0, annual_gwh=18.0)
        assert result["payback_years"] > 0

    def test_zero_gwh_does_not_crash(self):
        result = financial.calculate(total_mw=10.0, annual_gwh=0.0)
        assert result["payback_years"] >= 999.0

    def test_investment_tl_equals_usd_times_rate(self):
        result = financial.calculate(total_mw=5.0, annual_gwh=10.0)
        assert result["total_investment_tl"] == pytest.approx(
            result["total_investment_usd"] * result["usd_tl"], rel=1e-3
        )

    def test_logistics_usd_in_capex_and_payback(self):
        """Sprint 13: lojistik USD, CAPEX'e ve geri ödemeye dahil;
        uzun yol-mesafe → daha çok yakıt → daha geç geri ödeme.

        TR yolundan (saatlik mahsuplaşma) bağımsız davranışı doğrulamak için
        DEFAULT ülke kullanıyoruz — lojistik hesabı ülke-agnostik."""
        near = financial.calculate(total_mw=50.0, annual_gwh=110.0,
                                    grid_km=2.0, road_km=1.0,
                                    country_code="DEFAULT")
        far = financial.calculate(total_mw=50.0, annual_gwh=110.0,
                                   grid_km=60.0, road_km=5.0,
                                   country_code="DEFAULT")
        log = far["logistics"]
        # USD anahtarları, TL anahtarları YOK
        assert {"total_usd", "fuel_cost_usd", "road_improvement_usd",
                "diesel_usd_per_liter", "haul_km"}.issubset(log)
        assert "total_tl" not in log and "fuel_cost_tl" not in log
        # Uzak bağlantı → daha pahalı lojistik → daha yüksek CAPEX + payback
        assert far["logistics"]["total_usd"] > near["logistics"]["total_usd"] > 0
        assert far["total_investment_usd"] > near["total_investment_usd"]
        assert far["payback_years"] > near["payback_years"]

    def test_tr_rooftop_savings_drive_finite_payback(self):
        """TR ÇATI/öz-tüketim (project_type=rooftop): tasarruf pozitif cashflow →
        payback < 999, mahsuplaşma detayı döner.

        Eski hata: settlement net'i (negatif) gelir sanılıyor, payback hep 999'du.
        """
        r = financial.calculate(
            total_mw=2.0, annual_gwh=4.0,
            country_code="TR", lat=37.87, lon=32.49, area_ha=4.0,
            annual_consumption_mwh=3000, project_type="rooftop",
        )
        assert r["annual_revenue_usd"] > 0          # tasarruf = gelir, pozitif
        assert r["net_annual_cashflow_usd"] > 0     # tasarruf - OPEX > 0
        assert 0 < r["payback_years"] < 999.0
        sd = r["settlement_detail"]
        assert sd["annual_savings_tl"] > 0
        assert sd["baseline_cost_tl"] >= sd["annual_savings_tl"]
        assert sd["tariff_breakdown"]["kdv_tl"] > 0

    def test_tr_ground_mount_uses_sales_model(self):
        """TR ARAZİ (varsayılan project_type=ground_mount): şebekeye satış modeli,
        mahsuplaşma DEĞİL. Gelir = üretim × satış fiyatı (ppa 0.068 $/kWh).

        Mevzuat: boş arazi GES tüketim tesisine bağlı olmadığından mahsuplaşma
        yapamaz → satış modeli. Çıktıda mahsuplaşmaya özgü settlement_detail OLMAZ.
        """
        r = financial.calculate(
            total_mw=2.0, annual_gwh=4.0,
            country_code="TR", lat=37.87, lon=32.49, area_ha=4.0,
        )
        # Satış geliri = 4.0 GWh × 1e6 × 0.068 $/kWh = 272.000 $
        assert r["annual_revenue_usd"] == round(4.0 * 1_000_000 * 0.068)
        assert r["net_annual_cashflow_usd"] > 0
        assert 0 < r["payback_years"] < 999.0
        assert "settlement_detail" not in r       # arazi satış → mahsuplaşma yok
        assert r["country_code"] == "TR"

    def test_diesel_price_defaults_for_unknown_country(self):
        """Bilinmeyen ülke → DEFAULT mazot 1.20 USD/L (global ortalama)."""
        r = financial.calculate(total_mw=20.0, annual_gwh=44.0,
                                 grid_km=10.0, country_code="ZZ")
        assert r["logistics"]["diesel_usd_per_liter"] == 1.20
