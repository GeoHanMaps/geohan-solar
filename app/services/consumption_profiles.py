"""
Türkiye saatlik mahsuplaşma için tüketim profili şablonları.

Her profil 24 saatlik normalize edilmiş tüketim pattern'idir.
Değerler saatlik toplamın yüzdesi olarak ifade edilir (%).
Kullanıcının yıllık tüketimi (MWh) ile çarpılarak saatlik tüketim bulunur.

Kaynak: Türkiye'deki tipik abone grupları (EPDK/EDAŞ raporları, TEİAş yük profili).
"""
from typing import Literal

# Tipik tüketim profilleri — 24 saat için yüzde dağılımı
# Her satır: [saat00, saat01, ..., saat23] yüzde olarak
# Toplam her zaman 100.0 olmalı

PROFILES: dict[str, list[float]] = {
    # Sanayi tesisi: 3 vardiya, sürekli yüksek tüketim
    # Gece ve gündüz nispeten dengeli, mesai başlangıcı/bitişi küçük pikler
    "industrial": [
        3.5, 3.3, 3.2, 3.1, 3.2, 3.5,  # 00-05
        4.0, 4.5, 4.8, 4.7, 4.5, 4.3,  # 06-11
        4.0, 3.8, 3.8, 4.0, 4.5, 5.0,  # 12-17
        5.2, 5.0, 4.5, 4.2, 4.0, 3.7,  # 18-23
    ],
    # Otel: 24 saat hizmet, akşam pik, gece düşük
    "hotel": [
        2.5, 2.2, 2.0, 1.8, 1.8, 2.0,  # 00-05
        3.0, 4.0, 5.0, 5.5, 5.5, 5.0,  # 06-11
        5.0, 4.5, 4.5, 5.0, 5.5, 6.5,  # 12-17
        7.0, 7.5, 7.0, 5.5, 4.0, 3.0,  # 18-23
    ],
    # Okul/kamu: gündüz yoğun, gece düşük
    "school": [
        1.0, 0.8, 0.6, 0.5, 0.5, 0.8,  # 00-05
        2.0, 5.0, 7.0, 8.0, 8.5, 8.0,  # 06-11
        7.5, 6.5, 5.5, 5.0, 4.5, 5.0,  # 12-17
        6.0, 5.5, 4.5, 3.5, 2.5, 1.8,  # 18-23
    ],
    # Tarım/sulama: yaz aylarında gündüz yoğun, gece çok az
    "agriculture": [
        0.5, 0.3, 0.2, 0.2, 0.3, 0.5,  # 00-05
        2.0, 5.0, 8.0, 9.0, 9.5, 9.0,  # 06-11
        9.0, 8.5, 8.0, 7.5, 6.0, 4.0,  # 12-17
        2.5, 1.5, 0.8, 0.5, 0.5, 0.5,  # 18-23
    ],
    # Mesken (konut): akşam pik, gece düşük, gündüz orta
    "residential": [
        2.0, 1.5, 1.2, 1.0, 1.0, 1.5,  # 00-05
        2.5, 3.0, 3.5, 3.5, 3.0, 3.0,  # 06-11
        3.0, 2.5, 2.5, 3.0, 4.0, 6.0,  # 12-17
        8.0, 9.5, 9.0, 7.0, 5.0, 3.0,  # 18-23
    ],
    # Ofis: mesai saatlerinde yoğun
    "office": [
        0.8, 0.5, 0.3, 0.2, 0.3, 0.5,  # 00-05
        1.5, 4.0, 6.5, 8.0, 8.5, 8.0,  # 06-11
        7.5, 6.5, 6.0, 6.0, 6.5, 7.0,  # 12-17
        6.0, 4.5, 3.0, 2.0, 1.5, 1.0,  # 18-23
    ],
}

# Mevsimsel düzeltme katsayıları (kış/yaz/ilkbahar-sonbahar)
# Sanayi: nispeten sabit. Tarım: yazın çok yüksek.
# Mesken: kışın yüksek (ısıtma), yazın orta (soğutma).
SEASONAL_FACTORS: dict[str, dict[str, float]] = {
    "industrial":    {"winter": 1.05, "spring": 0.98, "summer": 1.00, "autumn": 0.97},
    "hotel":         {"winter": 0.90, "spring": 0.95, "summer": 1.15, "autumn": 1.00},
    "school":        {"winter": 1.10, "spring": 0.95, "summer": 0.70, "autumn": 1.05},
    "agriculture":   {"winter": 0.50, "spring": 0.80, "summer": 1.60, "autumn": 0.90},
    "residential":   {"winter": 1.15, "spring": 0.90, "summer": 1.05, "autumn": 0.90},
    "office":        {"winter": 1.05, "spring": 0.97, "summer": 1.03, "autumn": 0.95},
}


ProfileType = Literal[
    "industrial", "hotel", "school",
    "agriculture", "residential", "office"
]


def validate_profile(profile_name: str) -> bool:
    """Profil adı geçerli mi kontrol et."""
    return profile_name in PROFILES


def list_profiles() -> list[str]:
    """Kullanılabilir profil listesi."""
    return list(PROFILES.keys())


def get_hourly_consumption(
    annual_mwh: float,
    profile_name: ProfileType = "industrial",
    month: int = 1,  # 1-12
) -> list[float]:
    """
    Yıllık tüketim → 24 saatlik tüketim profili (MWh/saat).

    annual_mwh:    Yıllık toplam tüketim (MWh)
    profile_name:  Tüketim profili adı
    month:         Ay (1-12) — mevsimsel düzeltme için

    Dönen: 24 elemanlı [MWh/saat]
    """
    profile = PROFILES.get(profile_name)
    if not profile:
        profile = PROFILES["industrial"]  # fallback

    # Profil yüzdeleri elle girildi (88-102 arası dalgalanıyor). Toplam tüketim
    # korunsun diye 100'e normalize ediyoruz — profil ŞEKLİ önemli, ölçek değil.
    total_pct = sum(profile) or 100.0
    normalized = [pct * (100.0 / total_pct) for pct in profile]

    # Mevsim faktörü
    season = _month_to_season(month)
    factor = SEASONAL_FACTORS.get(profile_name, {}).get(season, 1.0)

    # Saatlik tüketim = (yüzde/100) × (yıllık / 365) × mevsim faktörü
    daily_avg_mwh = annual_mwh / 365 * factor
    return [daily_avg_mwh * (pct / 100) for pct in normalized]


def _month_to_season(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"
