import json
import math
import defusedxml.ElementTree as ET
import requests
from pathlib import Path
from app.config import settings

_COUNTRY_COSTS_FILE = Path(__file__).parent.parent.parent / "config" / "country_costs.json"
_country_data: dict = {}

PROJECT_LIFE_YEARS = 25


def _load_country_data() -> dict:
    global _country_data
    if not _country_data:
        _country_data = json.loads(_COUNTRY_COSTS_FILE.read_text(encoding="utf-8"))
    return _country_data


def get_country_config(country_code: str) -> dict:
    data = _load_country_data()
    cc = country_code.upper() if country_code else "DEFAULT"
    if cc in data and not cc.startswith("_"):
        return data[cc]
    return data["DEFAULT"].copy()


def get_usd_tl() -> float:
    try:
        r = requests.get(settings.tcmb_url, timeout=10)
        root = ET.fromstring(r.content)
        for c in root.findall("Currency"):
            if c.get("Kod") == "USD":
                return float(c.find("ForexSelling").text.replace(",", "."))
    except Exception:
        pass
    return 38.0


def _grid_voltage(total_mw: float, cfg: dict) -> str:
    if total_mw < cfg.get("mv_threshold_mw", 5):
        return "34kv"
    if total_mw <= cfg.get("hv_threshold_mw", 50):
        return "154kv"
    return "380kv"


def _grid_connection_cost_usd(grid_km: float, total_mw: float, cfg: dict) -> dict:
    voltage = _grid_voltage(total_mw, cfg)
    cost_per_km = cfg["grid_cost_per_km"].get(voltage, 200000)
    substation_usd = total_mw * 25_000
    line_usd = grid_km * cost_per_km
    return {
        "voltage_level": voltage,
        "line_km": round(grid_km, 1),
        "line_cost_usd": round(line_usd, 0),
        "substation_cost_usd": round(substation_usd, 0),
        "total_usd": round(line_usd + substation_usd, 0),
    }


def _logistics_cost_usd(
    haul_km: float,
    total_mw: float,
    cfg: dict,
) -> dict:
    """Lojistik (yakıt + erişim yolu iyileştirme) — USD, global.

    haul_km = yol-rotalı taşıma mesafesi (şebeke koridoru + erişim spuru).
    Mazot fiyatı ülke-bazlı USD (`diesel_usd_per_liter`); ülke verisi
    yoksa global ortalama 1.20 $/L. Sonuç IRR/geri ödemeye dahildir.
    """
    logistics_factor = cfg.get("logistics_factor", 1.0)
    truck_trips = math.ceil(12 * logistics_factor * total_mw)

    fuel_l_per_100km = 35.0
    diesel_usd_per_l = float(cfg.get("diesel_usd_per_liter", 1.20))
    round_trip_km = haul_km * 2
    fuel_per_trip_l = round_trip_km * fuel_l_per_100km / 100
    fuel_total_l = truck_trips * fuel_per_trip_l
    fuel_cost_usd = fuel_total_l * diesel_usd_per_l

    road_improvement_usd = 0.0
    if haul_km > 2:
        rd_per_km = cfg.get("road_improvement_usd_per_km", 25_000)
        road_improvement_usd = min(haul_km, 20) * rd_per_km * logistics_factor

    total_usd = fuel_cost_usd + road_improvement_usd
    return {
        "truck_trips": truck_trips,
        "road_km": round(haul_km, 1),
        "haul_km": round(haul_km, 1),
        "diesel_usd_per_liter": round(diesel_usd_per_l, 2),
        "fuel_liters": round(fuel_total_l, 0),
        "fuel_cost_usd": round(fuel_cost_usd, 0),
        "road_improvement_usd": round(road_improvement_usd, 0),
        "total_usd": round(total_usd, 0),
    }


def _irr_bisection(
    investment_usd: float,
    net_annual_cashflow_usd: float,
    n: int = PROJECT_LIFE_YEARS,
) -> float:
    """IRR via bisection on NPV = 0. Returns decimal (0.08 = 8%)."""
    if net_annual_cashflow_usd <= 0:
        return -1.0

    def pv_annuity(r: float) -> float:
        if abs(r) < 1e-9:
            return float(n)
        return (1 - (1 + r) ** -n) / r

    def npv(r: float) -> float:
        return -investment_usd + net_annual_cashflow_usd * pv_annuity(r)

    lo, hi = -0.99, 1.00
    # Narrow search range
    if npv(0.0) >= 0:
        lo = 0.0
    else:
        hi = 0.0

    for _ in range(60):
        if abs(hi - lo) < 1e-7:
            break
        mid = (lo + hi) / 2
        if npv(mid) >= 0:
            lo = mid
        else:
            hi = mid

    return (lo + hi) / 2


def _calculate_tr_rooftop(
    total_mw: float,
    annual_gwh: float,
    lat: float,
    lon: float,
    grid_km: float = 0.0,
    road_km: float = 0.0,
    area_ha: float = 10.0,
    annual_consumption_mwh: float | None = None,
    consumption_profile: str = "industrial",
) -> dict:
    """
    Türkiye ÇATI / öz-tüketim GES — saatlik mahsuplaşma hesabı.
    EPDK 02.04.2026 / 33212 sayılı RG.

    NOT: Mahsuplaşma yalnızca tüketim tesisine bağlı (çatı/öz-tüketim) GES için
    geçerlidir; santralin değeri öz-tüketimle kaçınılan perakende faturadır.
    Şebekeye satış amaçlı ARAZİ GES bu yolu KULLANMAZ → generic satış modeli
    (bkz. calculate, project_type="ground_mount").

    annual_consumption_mwh=None → tarama modu: yıllık üretimin yarısı kadar
    on-site tüketim varsayılır (screen_mode=True işaretlenir). Çatı modülü
    gerçek tüketim girişiyle çağırmalıdır.
    """
    from app.services.settlement_tr import calculate_settlement

    screen_mode = annual_consumption_mwh is None
    if screen_mode:
        annual_consumption_mwh = max(annual_gwh * 1000 * 0.5, 100.0)

    cfg = get_country_config("TR")
    usd_tl = get_usd_tl()

    epc_per_mw = cfg.get("epc_usd_per_mw", settings.investment_per_mw_usd)
    base_investment_usd = total_mw * epc_per_mw

    grid_cost = _grid_connection_cost_usd(grid_km, total_mw, cfg)
    haul_km = grid_km + road_km
    logistics = _logistics_cost_usd(haul_km, total_mw, cfg)

    total_investment_usd = (
        base_investment_usd + grid_cost["total_usd"] + logistics["total_usd"]
    )
    total_investment_tl = total_investment_usd * usd_tl

    settlement = calculate_settlement(
        lat=lat, lon=lon,
        installed_mw=total_mw,
        area_ha=area_ha,
        annual_consumption_mwh=annual_consumption_mwh,
        consumption_profile=consumption_profile,
        usd_tl=usd_tl,
    )

    # Santralin gerçek geliri = öz-tüketimle kaçınılan perakende elektrik faturası.
    # (Açık enerjinin şebeke maliyeti solar olsa da olmasa da ödenir → cashflow'a girmez.)
    annual_savings_usd = settlement["annual_savings_usd"]
    annual_savings_tl = settlement["annual_savings_tl"]

    # O&M maliyeti
    opex_usd_per_mw_yr = cfg.get("opex_usd_per_mw_year", 7_000)
    annual_opex_usd = total_mw * opex_usd_per_mw_yr

    # Net cashflow = öz-tüketim tasarrufu - OPEX
    net_annual_usd = annual_savings_usd - annual_opex_usd
    financing_rate = cfg.get("financing_rate", 0.12)

    payback = total_investment_usd / max(net_annual_usd, 0.001) if net_annual_usd > 0 else 999.0
    irr_raw = _irr_bisection(total_investment_usd, max(net_annual_usd, 0.001))
    irr_pct = round(irr_raw * 100, 1)

    return {
        "country_code":              "TR",
        "country_name":              "Türkiye (Saatlik Mahsuplaşma)",
        "usd_tl":                    round(usd_tl, 2),
        "epc_per_mw_usd":            epc_per_mw,
        "base_investment_usd":       round(base_investment_usd, 0),
        "grid_connection":           grid_cost,
        "logistics":                 logistics,
        "total_investment_usd":      round(total_investment_usd, 0),
        "total_investment_tl":       round(total_investment_tl, 0),
        "ppa_usd_per_kwh":           cfg.get("ppa_usd_per_kwh", 0.068),
        "annual_revenue_usd":        round(annual_savings_usd, 0),
        "annual_revenue_tl":         round(annual_savings_tl, 0),
        "opex_usd_per_mw_year":      opex_usd_per_mw_yr,
        "annual_opex_usd":           round(annual_opex_usd, 0),
        "net_annual_cashflow_usd":   round(net_annual_usd, 0),
        "financing_rate":            financing_rate,
        "payback_years":             round(payback, 1),
        "irr_estimate":              irr_pct,
        "grid_reliability":          cfg.get("grid_reliability", 0.88),
        "settlement_detail": {
            "screen_mode":           screen_mode,
            "assumed_consumption_mwh": round(annual_consumption_mwh, 1) if screen_mode else None,
            "total_generation_mwh":  settlement["total_generation_mwh"],
            "total_consumption_mwh": settlement["total_consumption_mwh"],
            "self_consumed_mwh":     settlement["self_consumed_mwh"],
            "excess_energy_mwh":     settlement["excess_energy_mwh"],
            "deficit_energy_mwh":    settlement["deficit_energy_mwh"],
            "self_consumption_pct":  settlement["self_consumption_pct"],
            "annual_savings_tl":     settlement["annual_savings_tl"],
            "annual_grid_cost_tl":   settlement["annual_grid_cost_tl"],
            "baseline_cost_tl":      settlement["baseline_cost_tl"],
            "tariff_breakdown":      settlement["tariff_breakdown"],
            "annual_ghi_kwh_m2":     settlement["annual_ghi_kwh_m2"],
            "capacity_limit":        settlement["capacity_limit_check"],
            "ptf_source":            settlement["ptf_source"],
            "note":                  settlement["note"],
        },
    }


def calculate(
    total_mw: float,
    annual_gwh: float,
    grid_km: float = 0.0,
    road_km: float = 0.0,
    country_code: str = "DEFAULT",
    # Türkiye saatlik mahsuplaşma parametreleri (opsiyonel; verilmezse tarama modu)
    lat: float | None = None,
    lon: float | None = None,
    area_ha: float = 10.0,
    annual_consumption_mwh: float | None = None,
    consumption_profile: str = "industrial",
    project_type: str = "ground_mount",
) -> dict:
    # GES tipi ayrımı (mevzuat gerçeği):
    #   • rooftop  → çatı/öz-tüketim, tüketim tesisine bağlı → TR saatlik mahsuplaşma
    #                (gelir = öz-tüketimle kaçınılan perakende fatura). EPDK 02.04.2026.
    #   • ground_mount (varsayılan) → arazi, şebekeye SATIŞ → gelir = üretim × satış
    #                fiyatı. TR dahil tüm ülkeler ortak satış modelini kullanır.
    # Boş arazi GES mahsuplaşma YAPAMAZ (ilişkili tüketim tesisi yok) → satış modeli.
    if country_code.upper() == "TR" and project_type == "rooftop":
        if lat is None or lon is None:
            raise ValueError(
                "Türkiye çatı/öz-tüketim mahsuplaşma hesabı için lat/lon zorunludur. "
                "Tarama modunda tüketim verilmesi opsiyoneldir."
            )
        return _calculate_tr_rooftop(
            total_mw=total_mw,
            annual_gwh=annual_gwh,
            lat=lat,
            lon=lon,
            grid_km=grid_km,
            road_km=road_km,
            area_ha=area_ha,
            annual_consumption_mwh=annual_consumption_mwh,
            consumption_profile=consumption_profile,
        )

    cfg = get_country_config(country_code)
    usd_tl = get_usd_tl()

    epc_per_mw = cfg.get("epc_usd_per_mw", settings.investment_per_mw_usd)
    base_investment_usd = total_mw * epc_per_mw

    grid_cost = _grid_connection_cost_usd(grid_km, total_mw, cfg)
    # Taşıma mesafesi = şebeke yol-rotası koridoru + erişim spuru.
    haul_km = grid_km + road_km
    logistics = _logistics_cost_usd(haul_km, total_mw, cfg)

    financing_rate = cfg.get("financing_rate", 0.10)

    # Lojistik artık CAPEX'in parçası → IRR/geri ödemeye yansır.
    total_investment_usd = (
        base_investment_usd + grid_cost["total_usd"] + logistics["total_usd"]
    )
    total_investment_tl = total_investment_usd * usd_tl

    # Annual revenue in both currencies
    ppa_usd = cfg.get("ppa_usd_per_kwh", 0.045)
    annual_revenue_usd = annual_gwh * 1_000_000 * ppa_usd
    annual_revenue_tl = annual_revenue_usd * usd_tl

    # Annual O&M cost
    opex_usd_per_mw_yr = cfg.get("opex_usd_per_mw_year", 7_000)
    annual_opex_usd = total_mw * opex_usd_per_mw_yr

    # Payback in USD terms (independent of exchange rate)
    net_annual_usd = annual_revenue_usd - annual_opex_usd
    payback = total_investment_usd / net_annual_usd if net_annual_usd > 0 else 999.0

    # IRR over 25yr project life (decimal)
    irr_raw = _irr_bisection(total_investment_usd, net_annual_usd)
    irr_pct = round(irr_raw * 100, 1)   # stored as %, e.g. 8.3 for 8.3%

    return {
        "country_code":             country_code.upper(),
        "country_name":             cfg.get("name", country_code),
        "usd_tl":                   round(usd_tl, 2),
        "epc_per_mw_usd":           epc_per_mw,
        "base_investment_usd":      round(base_investment_usd, 0),
        "grid_connection":          grid_cost,
        "logistics":                logistics,
        "total_investment_usd":     round(total_investment_usd, 0),
        "total_investment_tl":      round(total_investment_tl, 0),
        "ppa_usd_per_kwh":          ppa_usd,
        "annual_revenue_usd":       round(annual_revenue_usd, 0),
        "annual_revenue_tl":        round(annual_revenue_tl, 0),
        "opex_usd_per_mw_year":     opex_usd_per_mw_yr,
        "annual_opex_usd":          round(annual_opex_usd, 0),
        "net_annual_cashflow_usd":  round(net_annual_usd, 0),
        "financing_rate":           financing_rate,
        "payback_years":            round(payback, 1),
        "irr_estimate":             irr_pct,
        "grid_reliability":         cfg.get("grid_reliability", 0.75),
    }
