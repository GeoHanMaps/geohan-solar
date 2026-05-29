"""
Hourly Solar Module — PVGIS TMY ile saatlik üretim profili (8760 saat).

Saatlik mahsuplaşma hesabı için gerekli olan saatlik GHI profilini
PVGIS Typical Meteorological Year API'sinden çeker.

Kullanım:
    profile = get_hourly_profile(lat=37.87, lon=32.49)
    profile["hourly"]  → 8760 elemanlı [{hour, ghi_kwh_m2}, ...]
    profile["monthly_avg"] → 12 × 24 matris (ay × saat)
"""
import requests
from typing import TypedDict


class HourlyRecord(TypedDict, total=False):
    hour: int       # 0-23 (yerel saat)
    ghi_kwh_m2: float  # kWh/m² (GHI / 1000)


class HourlyProfile(TypedDict):
    lat: float
    lon: float
    hourly: list[HourlyRecord]        # 8760 kayıt
    monthly_avg: list[list[float]]    # 12 × 24 matris
    annual_ghi_kwh_m2: float          # yıllık toplam


_PVGIS_TMY_URL = "https://re.jrc.ec.europa.eu/api/v5_2/tmy"


def get_hourly_profile(lat: float, lon: float) -> HourlyProfile:
    """
    8760 saatlik TMY profili (PVGIS → PVGIS-SARAH2 + ERA5).

    Dönen:
        hourly:       Her saat için GHI (kWh/m²)
        monthly_avg:  Ay × saat matrisi (12×24)
        annual_ghi:   Yıllık toplam GHI (kWh/m²)
    """
    url = f"{_PVGIS_TMY_URL}?lat={lat}&lon={lon}&outputformat=json"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    raw = r.json()
    tmy_hourly = raw["outputs"]["tmy_hourly"]

    monthly: dict[int, dict[int, list[float]]] = {}

    records: list[HourlyRecord] = []
    for entry in tmy_hourly:
        time_str = entry["time(UTC)"]
        month = int(time_str[4:6])
        hour = int(time_str[9:11])
        ghi_w_m2 = entry.get("G(h)", 0.0)
        ghi_kwh = ghi_w_m2 / 1000.0

        records.append(HourlyRecord(hour=hour, ghi_kwh_m2=ghi_kwh))

        monthly.setdefault(month, {}).setdefault(hour, []).append(ghi_kwh)

    # 12 × 24 matris
    monthly_avg: list[list[float]] = []
    for m in range(1, 13):
        row: list[float] = []
        for h in range(24):
            vals = monthly.get(m, {}).get(h, [0.0])
            row.append(sum(vals) / max(len(vals), 1))
        monthly_avg.append(row)

    annual_ghi = sum(r["ghi_kwh_m2"] for r in records)

    return HourlyProfile(
        lat=lat,
        lon=lon,
        hourly=records,
        monthly_avg=monthly_avg,
        annual_ghi_kwh_m2=round(annual_ghi, 1),
    )


def monthly_hourly_matrix(lat: float, lon: float) -> list[list[float]]:
    """
    Sadece 12×24 matris döndür — GHI kWh/m² × (ay, saat).
    Mevcut solar.py'deki aylık toplamlarla uyumlu.
    """
    return get_hourly_profile(lat, lon)["monthly_avg"]


def estimate_hourly_generation(
    hourly_ghi: list[float],
    installed_mw: float,
    area_ha: float,
    system_loss: float = 0.14,
    gcr: float = 0.4,
) -> list[float]:
    """
    Saatlik GHI → saatlik elektrik üretimi (MWh).

    hourly_ghi:    8760 elemanlı [kWh/m²/saat]
    installed_mw:  Kurulu güç (MW)
    area_ha:       Arazi büyüklüğü (hektar)
    system_loss:   Sistem kaybı (varsayılan %14)
    gcr:           Ground Coverage Ratio (varsayılan 0.4)

    Basit model: E = GHI × panel_alanı × verim × (1 - loss)
    Panel verimi %20 varsayılır.
    """
    panel_eff = 0.20
    area_m2 = area_ha * 10_000 * gcr
    peak_power_mw = area_m2 * panel_eff / 1_000  # 1 sun = 1 kW/m²

    # installed_mw'a göre scale
    scale = min(1.0, installed_mw / max(peak_power_mw, 0.01))

    generation = []
    for ghi in hourly_ghi:
        mwh = ghi * area_m2 * panel_eff * (1 - system_loss) * scale / 1000
        generation.append(round(mwh, 4))

    return generation
