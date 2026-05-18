"""
Sprint 13 — Pilot grid_km'leri yol-metriğine çevir (arazi-detour ölçeği).

Üretim artık trafoya GERÇEK yol mesafesi kullanıyor (routing.route).
Pilot kalibrasyon seti tutarlı olsun diye uzman-küratör düz-çizgi
grid_km'leri, sahanın eğim+iklimine göre deterministik bir detour
faktörüyle yol-eşdeğerine çevrilir. Ağ YOK; tekrarlanabilir.

  grid_km_road = grid_km_straight × detour(slope_pct, climate)

Eski değer `grid_km_straight` olarak saklanır (provenans). Idempotent:
`grid_km_straight` zaten varsa o baz alınır (tekrar çalıştırılabilir).

Kullanım:
  python scripts/reroute_pilots.py            # kuru çalışma (tablo)
  python scripts/reroute_pilots.py --write    # pilot_sites.json güncelle
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITES_FILE = ROOT / "tests" / "validation" / "pilot_sites.json"

_ARID = {"BWh", "BWk", "BSh", "BSk"}


def detour_factor(slope_pct: float, climate_koppen: str) -> float:
    """Düz-çizgi→yol detour. Eğim baskın; düz kurak arazide yollar düz."""
    if slope_pct > 12:
        return 1.70          # dağlık — vadi/serpantin
    if slope_pct > 8:
        return 1.45          # tepelik
    if slope_pct > 3:
        return 1.30          # dalgalı
    # slope ≤ 3 (düz)
    return 1.15 if climate_koppen in _ARID else 1.25


def main(write: bool = False) -> None:
    sites: list[dict] = json.loads(SITES_FILE.read_text(encoding="utf-8"))

    print(f"{'Site':<20}{'iklim':<6}{'eğim':>5}{'detour':>8}"
          f"{'düz_km':>9}{'yol_km':>9}")
    print("-" * 60)

    for s in sites:
        inp = s["inputs"]
        # Idempotent: zaten çevrilmişse düz-çizgi bazını koru
        straight = s.get("grid_km_straight", inp["grid_km"])
        f = detour_factor(inp["slope_pct"], s.get("climate_koppen", ""))
        road = round(straight * f, 1)

        print(f"{s['id']:<20}{s.get('climate_koppen',''):<6}"
              f"{inp['slope_pct']:>5}{f:>8.2f}{straight:>9.1f}{road:>9.1f}")

        if write:
            s["grid_km_straight"] = straight
            s["grid_km_detour_factor"] = f
            inp["grid_km"] = road
            note = (f" [Sprint13: grid_km düz-çizgi {straight}→yol {road} "
                    f"(×{f} arazi-detour)]")
            if "[Sprint13" not in s.get("expert_notes", ""):
                s["expert_notes"] = s.get("expert_notes", "") + note

    if write:
        SITES_FILE.write_text(
            json.dumps(sites, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"\n✓ {SITES_FILE} güncellendi ({len(sites)} saha).")
        print("  Sonra: python scripts/pilot_validation.py --save")
    else:
        print("\n(kuru çalışma — yazmak için --write)")


if __name__ == "__main__":
    main(write="--write" in sys.argv)
