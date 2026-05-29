"""
Tüketim profilleri testleri.
"""
import pytest
from app.services.consumption_profiles import (
    validate_profile,
    list_profiles,
    get_hourly_consumption,
    PROFILES,
)


class TestConsumptionProfiles:
    def test_list_profiles(self):
        """En az 4 profil olmalı."""
        profiles = list_profiles()
        assert len(profiles) >= 4
        assert "industrial" in profiles
        assert "residential" in profiles

    def test_validate_profile(self):
        """Geçerli/geçersiz profil kontrolü."""
        assert validate_profile("industrial") is True
        assert validate_profile("hotel") is True
        assert validate_profile("nonexistent") is False

    def test_hourly_consumption_sum(self):
        """24 saatlik tüketim toplamı ≈ yıllık/365 olmalı."""
        con = get_hourly_consumption(
            annual_mwh=3650,
            profile_name="industrial",
            month=6,
        )
        assert len(con) == 24
        daily = sum(con)
        # 3650 / 365 = 10 MWh/gün (yaklaşık, mevsim faktörüyle)
        assert 8 < daily < 12

    def test_all_profiles_return_24_hours(self):
        """Her profil 24 saat döndürmeli."""
        for name in PROFILES:
            con = get_hourly_consumption(
                annual_mwh=1000,
                profile_name=name,
                month=1,
            )
            assert len(con) == 24
            assert all(c >= 0 for c in con)

    def test_seasonal_variation(self):
        """Aynı profilin farklı ayları farklı sonuç vermeli."""
        winter = get_hourly_consumption(3650, "agriculture", month=1)
        summer = get_hourly_consumption(3650, "agriculture", month=7)
        # Tarımda yaz tüketimi kıştan yüksek
        assert sum(summer) > sum(winter)

    def test_profile_distribution(self):
        """Profil yüzdeleri makul aralıkta; get_hourly_consumption tarafında normalize ediliyor."""
        for name, profile in PROFILES.items():
            total = sum(profile)
            assert 80.0 < total < 110.0, f"{name}: toplam {total} makul dışı"

    def test_normalize_preserves_daily_total(self):
        """get_hourly_consumption: profil 100 olmasa da günlük toplam = annual/365 × season factor."""
        # spring factor'ı en az değişken: industrial 0.98, school 0.95, hotel 0.95
        for name in ["industrial", "hotel", "school", "office"]:
            con = get_hourly_consumption(annual_mwh=3650, profile_name=name, month=4)
            daily = sum(con)
            assert 9.0 < daily < 10.5, f"{name} spring günlük {daily} (beklenen ~9.5–9.8)"
