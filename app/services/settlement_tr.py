"""
Türkiye Saatlik Mahsuplaşma Motoru (Settlement TR)

1 Mayıs 2026 itibarıyla yürürlüğe giren EPDK düzenlemesine göre:
  - Aylık mahsuplaşma → Saatlik mahsuplaşma
  - Her saat: üretim - tüketim = net enerji
    - Net pozitif (fazla) → YEKDEM'e bedelsiz (sıfır gelir)
    - Net negatif (açık) → şebekeden satın al (PTF × 1.xx)
  - Yıllık üretim ≤ 2 × yıllık tüketim
  - Depolama (batarya) opsiyonel: üretim gücüne kadar kurulum izni

Kullanım:
    result = calculate_settlement(
        lat=37.87, lon=32.49,
        installed_mw=5.0, area_ha=10.0,
        annual_consumption_mwh=3000,
        consumption_profile="industrial",
    )
"""
from typing import TypedDict, Optional

from app.services.hourly_solar import get_hourly_profile, estimate_hourly_generation
from app.services.consumption_profiles import get_hourly_consumption


# ─── Saatlik PTF Fiyat Profili ─────────────────────────────────────────────────
# Geçici: tipik bir gün için saatlik PTF profili (TL/MWh)
# EPİAş Şeffaflık Platformu API entegrasyonu sonra eklenecek.
# Kaynak: EPİAş 2025-2026 ortalama PTF verileri (hafta içi)
_TYPICAL_PTF_TL_PER_MWH: list[float] = [
    1200, 1100, 1000,  950,  950, 1000,   # 00-05: düşük talep
    1100, 1500, 2000, 2200, 2300, 2500,   # 06-11: yükseliş
    2600, 2800, 2700, 2600, 2500, 3000,   # 12-17: gündüz piki
    3500, 3800, 3600, 3000, 2200, 1500,   # 18-23: akşam piki
]

# Şebeke satış fiyatı (fazla enerji için) — saatlik mahsuplaşmada bu 0!
_GRID_SELL_PRICE_TL_PER_MWH = 0.0

# ─── Perakende Tarife Bileşenleri ──────────────────────────────────────────────
# Öz-tüketici şebekeden almadığı (ve açık varsa aldığı) her kWh için TOPTAN
# enerji bedelinin (PTF) üzerine eklenen kalemler. Hem açık enerjinin maliyetini
# hem de öz-tüketim tasarrufunu (kaçınılan fatura) bu perakende fiyatla hesaplarız.
#
# Bileşenler PTF'nin oranı olarak modellenir (dağıtım fiilen sabit kr/kWh'tir;
# saatlik PTF'ye orantılamak tarama-seviyesi bir yaklaşımdır):
#   1) Enerji bedeli      = PTF × 1.00  (toptan)
#   2) Dağıtım + perakende satış + fonlar (TRT payı, Enerji Fonu, BTV) = PTF × _GRID_FEES_RATE
#   3) KDV                = (1+2) × _KDV_RATE   (ara toplam üzerine)
_GRID_FEES_RATE = 0.20   # dağıtım + perakende hizmet + TRT/Enerji Fonu/BTV (PTF oranı)
_KDV_RATE = 0.20         # KDV %20 (ara toplam üzerine)

# Toplam perakende çarpanı: (1 + dağıtım/fon) × (1 + KDV)
_GRID_BUY_MULTIPLIER = (1.0 + _GRID_FEES_RATE) * (1.0 + _KDV_RATE)  # ≈ 1.44


class HourlySettlement(TypedDict):
    hour: int
    generation_mwh: float
    consumption_mwh: float
    net_mwh: float                 # pozitif = fazla, negatif = açık
    self_consumed_mwh: float       # min(üretim, tüketim) — anlık öz-tüketim
    ptf_tl_per_mwh: float
    grid_cost_tl: float            # açık varsa ödenecek
    savings_tl: float              # öz-tüketimle kaçınılan perakende fatura
    revenue_tl: float              # fazla varsa gelir (saatlik mahsuplaşmada 0)
    net_cost_tl: float             # o saatin net maliyeti (negatif = gider)


class SettlementResult(TypedDict):
    country: str
    hourly: list[HourlySettlement]
    total_generation_mwh: float
    total_consumption_mwh: float
    self_consumed_mwh: float       # toplam anlık öz-tüketim
    annual_ghi_kwh_m2: float
    annual_revenue_tl: float
    annual_savings_tl: float       # öz-tüketim tasarrufu = kaçınılan perakende fatura
    annual_savings_usd: float      # USD karşılığı (projenin gerçek geliri)
    annual_grid_cost_tl: float     # şebekeden alınan enerji ücreti (kalan fatura)
    baseline_cost_tl: float        # solarsız tam fatura (= tasarruf + kalan fatura)
    annual_net_tl: float           # revenue - grid_cost
    annual_net_usd: float          # USD karşılığı
    excess_energy_mwh: float       # mahsuplaşamayan fazla (bedelsiz)
    deficit_energy_mwh: float      # şebekeden alınan
    self_consumption_pct: float    # kendi üretimini ne kadar tüketti
    tariff_breakdown: dict         # tasarrufun fatura kalemlerine ayrımı (enerji/dağıtım/KDV)
    capacity_limit_check: dict     # 2x tavan kontrolü
    ptf_source: str                # "typical_profile" | "epias_api"
    note: str                      # düzenleme notu


def calculate_settlement(
    lat: float,
    lon: float,
    installed_mw: float,
    area_ha: float,
    annual_consumption_mwh: float,
    consumption_profile: str = "industrial",
    usd_tl: float = 38.0,
    system_loss: float = 0.14,
    ptf_profile: Optional[list[float]] = None,
) -> SettlementResult:
    """
    Türkiye saatlik mahsuplaşma hesabı.

    Parametreler:
        lat, lon:           Koordinatlar
        installed_mw:       Kurulu güç (MWp)
        area_ha:            Arazi (hektar)
        annual_consumption_mwh:  Yıllık tüketim (MWh)
        consumption_profile:     Tüketim profili adı
        usd_tl:             Dolar kuru
        system_loss:        Sistem kaybı
        ptf_profile:        24 saatlik PTF profili (TL/MWh)

    Dönen:
        SettlementResult — saatlik mahsuplaşma detayı + özet
    """
    # 1. Saatlik GHI profili (PVGIS TMY)
    profile = get_hourly_profile(lat, lon)
    hourly_ghi = [h["ghi_kwh_m2"] for h in profile["hourly"]]

    # 2. Saatlik üretim (8760 saat)
    generation = estimate_hourly_generation(
        hourly_ghi, installed_mw, area_ha, system_loss
    )

    # 3. PTF profili
    ptf = ptf_profile or _TYPICAL_PTF_TL_PER_MWH

    # 4. Tüketim profili — her ay farklı gün sayısı
    days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    hourly_consumption: list[float] = []
    for month in range(1, 13):
        days = days_in_month[month - 1]
        daily_profile = get_hourly_consumption(
            annual_consumption_mwh, consumption_profile, month
        )
        for _ in range(days):
            hourly_consumption.extend(daily_profile)

    # 5. Saatlik mahsuplaşma
    hourly_result: list[HourlySettlement] = []
    total_gen = 0.0
    total_con = 0.0
    total_excess = 0.0
    total_deficit = 0.0
    total_self_consumed = 0.0
    total_revenue_tl = 0.0
    total_grid_cost_tl = 0.0
    total_savings_tl = 0.0
    # Öz-tüketim tasarrufunun PTF (toptan) tabanı — fatura kalemi ayrımı için.
    savings_ptf_base_tl = 0.0

    for h_idx in range(8760):
        gen_mwh = generation[h_idx]
        con_mwh = hourly_consumption[h_idx]
        net_mwh = gen_mwh - con_mwh  # pozitif = fazla, negatif = açık

        ptf_price = ptf[h_idx % 24]

        # Anlık öz-tüketim: o saatte şebekeden almak yerine kendi ürettiğin enerji.
        # Bu enerji için perakende elektrik faturasından KURTULURSUN → tasarruf.
        self_consumed = min(gen_mwh, con_mwh)
        savings_tl = self_consumed * ptf_price * _GRID_BUY_MULTIPLIER

        # SAATLİK MAHSUPLAŞMA KURALLARI:
        # Her saat için ayrı ayrı hesaplama
        # Fazla enerji → YEKDEM'e bedelsiz (gelir = 0)
        # Açık → PTF + dağıtım/vergi ile şebekeden al
        if net_mwh > 0:
            # Fazla var — YEKDEM'e bedelsiz
            revenue_tl = 0.0
            grid_cost_tl = 0.0
            net_cost_tl = 0.0
            total_excess += net_mwh
        else:
            # Açık var — şebekeden perakende fiyatla al
            deficit = abs(net_mwh)
            cost = deficit * ptf_price * _GRID_BUY_MULTIPLIER
            revenue_tl = 0.0
            grid_cost_tl = cost
            net_cost_tl = -cost
            total_deficit += deficit

        total_gen += gen_mwh
        total_con += con_mwh
        total_self_consumed += self_consumed
        total_revenue_tl += revenue_tl
        total_grid_cost_tl += grid_cost_tl
        total_savings_tl += savings_tl
        savings_ptf_base_tl += self_consumed * ptf_price

        hourly_result.append(HourlySettlement(
            hour=h_idx,
            generation_mwh=round(gen_mwh, 4),
            consumption_mwh=round(con_mwh, 4),
            net_mwh=round(net_mwh, 4),
            self_consumed_mwh=round(self_consumed, 4),
            ptf_tl_per_mwh=ptf_price,
            grid_cost_tl=round(grid_cost_tl, 2),
            savings_tl=round(savings_tl, 2),
            revenue_tl=round(revenue_tl, 2),
            net_cost_tl=round(net_cost_tl, 2),
        ))

    # 6. Özet
    annual_net_tl = total_revenue_tl - total_grid_cost_tl
    # Solarsız tam fatura = tüm tüketim perakende fiyatla. Eşitlik:
    #   baseline = öz-tüketim tasarrufu + kalan şebeke faturası
    baseline_cost_tl = total_savings_tl + total_grid_cost_tl
    self_consumption = (
        (total_gen - total_excess) / max(total_gen, 0.01) * 100
        if total_gen > 0 else 0
    )

    # Tasarrufun fatura kalemlerine ayrımı (şeffaflık — KDV ayrıca gösterilir).
    #   enerji   = taban × 1.00
    #   dağıtım+ = taban × _GRID_FEES_RATE
    #   KDV      = taban × (1 + _GRID_FEES_RATE) × _KDV_RATE
    energy_tl = savings_ptf_base_tl
    grid_fees_tl = savings_ptf_base_tl * _GRID_FEES_RATE
    kdv_tl = savings_ptf_base_tl * (1.0 + _GRID_FEES_RATE) * _KDV_RATE
    tariff_breakdown = {
        "multiplier":            round(_GRID_BUY_MULTIPLIER, 3),
        "grid_fees_rate":        _GRID_FEES_RATE,
        "kdv_rate":              _KDV_RATE,
        "enerji_bedeli_tl":      round(energy_tl),
        "dagitim_ve_fonlar_tl":  round(grid_fees_tl),
        "kdv_tl":                round(kdv_tl),
        "toplam_tasarruf_tl":    round(total_savings_tl),
        "note": (
            "Öz-tüketim tasarrufu = kaçınılan perakende elektrik faturası. "
            "Enerji (PTF toptan) + dağıtım/perakende/fonlar + %20 KDV."
        ),
    }

    # 7. 2x tavan kontrolü
    capacity_check = check_capacity_limit(total_gen, annual_consumption_mwh)

    return SettlementResult(
        country="TR",
        hourly=hourly_result,
        total_generation_mwh=round(total_gen, 1),
        total_consumption_mwh=round(total_con, 1),
        self_consumed_mwh=round(total_self_consumed, 1),
        annual_ghi_kwh_m2=profile["annual_ghi_kwh_m2"],
        annual_revenue_tl=round(total_revenue_tl),
        annual_savings_tl=round(total_savings_tl),
        annual_savings_usd=round(total_savings_tl / max(usd_tl, 0.01)),
        annual_grid_cost_tl=round(total_grid_cost_tl),
        baseline_cost_tl=round(baseline_cost_tl),
        annual_net_tl=round(annual_net_tl),
        annual_net_usd=round(annual_net_tl / max(usd_tl, 0.01)),
        excess_energy_mwh=round(total_excess, 1),
        deficit_energy_mwh=round(total_deficit, 1),
        self_consumption_pct=round(self_consumption, 1),
        tariff_breakdown=tariff_breakdown,
        capacity_limit_check=capacity_check,
        ptf_source="typical_profile",
        note=(
            "Saatlik mahsuplaşma (EPDK 02.04.2026 / 33212 sayılı RG). "
            "Fazla enerji YEKDEM'e bedelsiz; santralin değeri = öz-tüketimle "
            "kaçınılan perakende elektrik faturası (tasarruf). "
            "EPİAş canlı PTF entegrasyonu için .env'ye EPTR_USERNAME + EPTR_PASSWORD ekleyin.",
        ),
    )


def check_capacity_limit(
    annual_generation_mwh: float,
    annual_consumption_mwh: float,
) -> dict:
    """
    2x tavan kontrolü: yıllık üretim ≤ 2 × yıllık tüketim.
    Aşan kısım YEKDEM'e bedelsiz.

    Dönen:
        {
            "within_limit": bool,
            "annual_generation_mwh": float,
            "annual_consumption_mwh": float,
            "max_allowed_mwh": float,
            "excess_mwh": float,
            "note": str
        }
    """
    max_allowed = annual_consumption_mwh * 2
    excess = max(0, annual_generation_mwh - max_allowed)
    within = annual_generation_mwh <= max_allowed

    if within:
        note = f"Üretim ({annual_generation_mwh:.0f} MWh) ≤ 2× tüketim ({max_allowed:.0f} MWh) ✅"
    else:
        note = (
            f"⚠️ Üretim ({annual_generation_mwh:.0f} MWh) > 2× tüketim ({max_allowed:.0f} MWh). "
            f"Aşan kısım ({excess:.0f} MWh) YEKDEM'e bedelsiz."
        )

    return {
        "within_limit": within,
        "annual_generation_mwh": round(annual_generation_mwh, 1),
        "annual_consumption_mwh": round(annual_consumption_mwh, 1),
        "max_allowed_mwh": round(max_allowed, 1),
        "excess_mwh": round(excess, 1),
        "note": note,
    }


def summarize_daily(hourly_settlement: list[HourlySettlement], day: int = 0) -> dict:
    """Belirli bir günün saatlik dökümü (debug/raporlama için)."""
    start = day * 24
    end = start + 24
    day_data = hourly_settlement[start:end]

    total_gen = sum(h["generation_mwh"] for h in day_data)
    total_con = sum(h["consumption_mwh"] for h in day_data)
    net_cost = sum(h["net_cost_tl"] for h in day_data)

    return {
        "day": day,
        "generation_mwh": round(total_gen, 2),
        "consumption_mwh": round(total_con, 2),
        "net_cost_tl": round(net_cost, 2),
        "hours": [{
            "h": h["hour"] % 24,
            "gen": h["generation_mwh"],
            "con": h["consumption_mwh"],
            "net": h["net_mwh"],
        } for h in day_data if h["generation_mwh"] > 0 or h["consumption_mwh"] > 0],
    }
