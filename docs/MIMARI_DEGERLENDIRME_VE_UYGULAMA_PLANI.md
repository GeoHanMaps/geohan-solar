# Mimari Değerlendirme + Uygulama Planı (Backend & Frontend Teslim)

> Yazar: Yazılım Mimarı · 2026-05-19
> Girdi: `PROFESYONEL_YOL_HARITASI.md` + `UZMAN_DEGERLENDIRME_RAPORLARI.md`
> + teşhis ("enerji fiziği + finans mühendisliği tarama-seviyesi").
> Bu doküman iki bölüm: **(A) Mimari Değerlendirme**, **(B) Uygulama
> Planı** (backend/frontend görev paketleri, kontratlar, kabul kriterleri).

---

# BÖLÜM A — MİMARİ DEĞERLENDİRME

## A.1 Teşhis doğru — mimari neden bunu kolaylaştırıyor

Mevcut hat (kod kanıtlı, `tasks.py`):

```
tasks.py (orkestratör)
  └ Faz-1 paralel I/O: terrain · solar · grid · access · legal(wdpa)
  └ Faz-2 yerel:       downscale → capacity → financial → mcda
```

- İyi haber: hat **zaten temiz katmanlı**. `capacity.py` yalnız MW
  döndürür; enerji (`annual_gwh`) tek satırda (`capacity.py:46`) ve
  yalnız `financial.calculate`'e akıyor. **MCDA enerjiye değil GHI-P50
  skoruna bağlı** → enerji modelini söküp yerine koymak **MCDA pilot
  kalibrasyonunu (13 saha) kırmaz.** Bu, riski düşüren kritik mimari
  gerçek.
- Dolayısıyla doğru kesme noktası nettir:
  - `capacity.calculate` → **MW tek kaynak, DOKUNULMAZ** (Karapınar
    0.614 fiziği; [[feedback_mw_ha_physics]])
  - **Yeni `yield.py`** → (MW, saha, 8760 meteo, sistem konfigürasyonu)
    → enerji P50/P90 + aylık profil + kayıp şelalesi + degradasyon vektörü
  - **`financial.py` v2** → girdi artık tek sayı değil, **enerji vektörü**
  - `mcda.py` → değişmez (GHI-P50 skoru aynı kalır)

## A.2 Kontrat-Önce yaklaşım (backend/frontend paralelleşsin)

En büyük mimari kaldıraç: **şemaları ÖNCE dondur.** Üç yeni şema bloğu
tanımlanır tanımlanmaz backend implementasyonu ile frontend (mock
kontrata karşı) paralel ilerler. Tanımlanacak kontratlar:

1. `EnergyYield` (specific_yield, pr_pct, capacity_factor_pct,
   p50_mwh, p90_mwh, p99_mwh, monthly[12], degradation_vector[N],
   loss_waterfall{...}, methodology, source, weather_years)
2. `FinancialResult` v2 (lcoe_real, lcoe_nominal, project_irr,
   equity_irr, npv, min_dscr, avg_dscr, payback_simple,
   payback_discounted, cashflow_table[N], debt{...}, sensitivity[...],
   monte_carlo{p50,p90})
3. `Provenance` + `Uncertainty` (her katman: source, fetched_at,
   dataset_version, resolution, fallback_level, quality_flag,
   value_sigma) — **tüm roller paylaşır, tek blok**

> Mimari kural: bu üç şema `app/schemas.py`'de PR olarak **ilk** girer;
> backend ve frontend bu noktadan sonra ayrışır.

## A.3 En kritik mimari karar: Bankable enerji = NOKTA analizi;
## heatmap tarama-seviyesi KALIR

- pvlib `ModelChain` 8760, nokta başına ~saniyeler — cache'lenebilir,
  kabul. Ama heatmap raster'ında **hücre başına 8760 infeasible**
  (binlerce hücre × 8760).
- **Karar:** "bankable enerji" (8760 + P90 + LCOE + DSCR + EYA raporu)
  yalnız **nokta analizi** ürünüdür (kredi-taşıyan, PDF/EYA = asıl
  monetize ürün — [[project_monetization]] ile birebir örtüşür).
  **Heatmap mevcut sabit-PR tarama modelinde KALIR** (ucuz, hızlı,
  doğru amaç: eleme/tarama). Bu, ürün hikâyesini de netleştirir:
  *heatmap = nerede bak; nokta analizi = bankable ön-fizibilite.*
- Sonuç: `heatmap.py`, `mcda.py`, `capacity.py` **dokunulmaz**; tüm
  ağır iş yeni `yield.py` + `financial.py` v2'de, yalnız `analyse_task`
  yolunda.

## A.4 Deterministik çekirdek + belirsizlik ayrımı

- pvlib ModelChain TMY+konfig verilince **deterministik** → mevcut
  "deterministik, lazy, disk-cache, graceful" ilkesine uyar.
- Belirsizlik iki kademe:
  - **Enerji P50/P90:** analitik/karesel birleştirme (yıllararası
    değişkenlik ⊕ model belirsizliği) — deterministik, hızlı, cache'li
  - **Finans dağılımı:** Monte-Carlo **sabit seed** (tekrarlanabilir +
    cache'lenebilir; rastgelelik mimari ilkeyi bozmasın)

## A.5 Meteo veri mimarisi (gizli en büyük iş kalemi)

- Mevcut `solar.py` yalnız **günlük GHI toplamı** çekiyor. ModelChain
  **saatlik** GHI + DNI/DHI + `temp_air` + `wind_speed` ister.
- Mimari öneri (kaynak önceliği, bankable hat):
  - **PVGIS TMY hourly endpoint** (G(h), Gb(n), Gd(h), T2m, WS10m
    doğrudan — ayrıştırma gereksiz, en temiz) → birincil
  - **NSRDB PSM3 hourly** (Amerika) → birincil
  - **Open-Meteo ERA5 hourly** (GHI+temp+wind) → fallback (ayrıştırma:
    Erbs/DISC)
- **8760 TMY = en ağır artefakt.** `solar.py` mevcut P50/P90 (MCDA için)
  hattıyla **çakışmaz, ek hat**. TMY artefaktı uzun-TTL cache
  (iklim stabil, 180–365g), saha-bazlı (`round(lat/lon,3)`).
- Mevcut `get_solar_stats` (GHI P50/P90 → MCDA) **aynen kalır**;
  yeni `get_tmy_8760` ayrı fonksiyon.

## A.6 Bağımlılık grafiği & doğru sıralama

```
Şema kontratları (A.2)  ──┐
                          ├─► Backend & Frontend paralel
ESG/CO₂ (ucuz quick-win) ─┘   (kontrata karşı)

yield.py (Faz 1) ──► financial.py v2 (Faz 2)   [SIKI KONTRAT BAĞI]
        │                    ▲
        └── enerji P90 vektörü ┘  (borç boyutlama bunu bekler)

uncertainty/provenance ── enine kesen (Faz 1'de enerji düzeyinde başlar)
grid hosting/curtailment ── Faz 1.5 (curtailment enerjiyi düşürür → 1'den sonra)
geomatik düzeltmeler ── bağımsız, küçük, erken (aspect/ROI/horizon)
```

- **Sıralama net:** Şema → (Geomatik fix + CO₂ quick-win paralel) →
  **yield.py** → **financial v2** → grid/curtailment → ESG genişletme.
- "Önce LCOE yapalım hızlı kazanım" **reddedilir** — yanlış üretim
  vektörüyle LCOE/DSCR yanlış olur; finans, enerjinin **müşterisidir**.

## A.7 Risk Kaydı (mimari)

| Risk | Etki | Azaltım |
|---|---|---|
| `pandapower` → `pandas<3` pin; pvlib uyumu | Orta | pvlib pandas 2.x ile uyumlu — CI'da pin'li doğrula, üst-pin koyma |
| Saatlik meteo payload/latency artışı | Orta | TMY artefakt cache (uzun TTL); PVGIS-TMY tek çağrı |
| `test_financial.*` kırılır (anüite→vektör) | Yüksek-beklenen | Testler kontrat v2'ye **bilinçli** güncellenir; pilot MCDA bandı kırılmaz (ayrı) |
| Enerji modeli yeni sayı üretir, "regresyon mu?" | Orta | Önce mevcut PR'a kalibre→eşle, sonra fiziği aç; benchmark Karapınar ≤%3 kilitli |
| pvlib hesap süresi (8760) job timeout | Orta | worker'da, lazy+cache; nokta-only (heatmap hariç) |
| Şema şişmesi / API kırılım | Orta | Additive şema (yeni alanlar opsiyonel), `job_records` JSONB esnek |
| Monte-Carlo non-determinizm cache bozar | Düşük | Sabit seed + girdi-hash cache anahtarı |

## A.8 Dokunulmazlar (tüm ekiplere bağlayıcı)

- `capacity.calculate` MW formülü · `mcda.py` skor & ağırlıklar ·
  13 pilot bandı · `heatmap.py` raster · Karapınar 0.614 benchmark
- `pandas<3` pin · Türkçe JSON `encoding="utf-8"` · graceful degrade
- Dış veri **işi bloklamaz**: standart/araştırma DEFAULT ile başla
  ([[feedback_no_external_data_blocker]])

---

# BÖLÜM B — UYGULAMA PLANI (Backend & Frontend Teslim Paketleri)

> Sprint numaraları öneridir; her faz commit-bölünebilir. Her görevin
> **kabul kriteri (KK)** ve **regresyon koruması (RK)** var.

## FAZ 0 — Kontratlar + Quick-Win (1 PR, herkesi açar)

### Backend
- `app/schemas.py`: `EnergyYield`, `FinancialResultV2`, `Provenance`,
  `Uncertainty` Pydantic modelleri (alanlar A.2'deki gibi, hepsi
  opsiyonel/additive; eski alanlar korunur)
- `tasks.py`: `AnalysisResult`'a yeni bloklar **opsiyonel** eklenir
  (None default → eski davranış bozulmaz)
- **Quick-win:** `app/services/esg.py` → `avoided_co2_tons_year =
  annual_gwh × ülke grid emisyon faktörü` (`config/country_costs.json`'a
  `grid_emission_factor_t_per_mwh`, DEFAULT araştırma değeri); `tasks.py`
  Faz-1 paralel fazına ekle (lat/lon-bağımsız, ucuz)
- **Geomatik fix (bağımsız, küçük):** `terrain.analyse` bakı → dairesel
  ortalama `atan2(Σsin,Σcos)`; `slope_p90_pct`'i `AnalysisResult`'a
  alan olarak çıkar
- **KK:** suite yeşil; yeni alanlar API'de None döner; CO₂ Karapınar'da
  makul (~ülke faktörü × GWh)
- **RK:** 13 pilot MCDA bandı + Karapınar 0.614 benchmark değişmez
  (bakı düzeltmesi `baki` skorunu kaydırabilir → pilot önce-sonra kıyas
  zorunlu; kayarsa bandı gerekçeyle güncelle, Opus-review)

### Frontend
- Mock kontrat fixture'ı (yeni şemaların örnek JSON'u)
- UI iskeleti: "Bankable" sekmesi (boş kartlar/grafik yer tutucu) +
  ESG mini-kart (CO₂ önlenen) — gerçek veri Faz 0 backend'den gelir
- Veri-rozet bileşeni (provenans/güven gösterimi — başta CO₂ + GHI'de)

---

## FAZ 1 — Enerji Çekirdeği (`yield.py`) ⭐

### Backend
- `app/services/yield.py` (YENİ, deterministik, ağsız çekirdek):
  - Girdi: `dc_mw` (capacity'den), `lat/lon`, TMY 8760, sistem konfig
    (tilt/azimut/tracking/panel_tech/bifacial/dc_ac)
  - pvlib `ModelChain`: ayrıştırma (PVGIS-TMY hazırsa atla) → Perez
    transpozisyon → IAM → hücre sıcaklığı (PVsyst/Faiman) → DC →
    inverter+gerçek clipping → AC/kablo/trafo (electrical.py ile
    tutarlı) → **kayıp şelalesi**
  - Tracker: gerçek-izleme + **backtracking**; bifasiyal:
    pvfactors/infinite-sheds + albedo
  - Degradasyon: yıl-1 LID + yıllık doğrusal → N-yıl vektör
  - **Enerji P50/P90/P99** (analitik karesel birleştirme)
  - Çıktı: `EnergyYield` (specific_yield kWh/kWp, PR%, CF%, p50/p90,
    monthly[12], degradation[N], loss_waterfall, methodology)
- `solar.py`: `get_tmy_8760(lat,lon)` (PVGIS-TMY → NSRDB-PSM3 →
  Open-Meteo-hourly), TMY artefakt uzun-TTL cache; `get_solar_stats`
  (MCDA) **dokunulmaz**
- `tasks.py`: Faz-2'ye `yield` adımı (capacity sonrası, financial
  öncesi); `AnalysisResult.energy = EnergyYield(...)`
- **Kalibrasyon kapısı:** ilk sürüm mevcut `performance_ratio`'ya
  kalibre → eşleştir → sonra tam fizik aç (iki aşamalı, ayrı commit)
- **KK:** Karapınar specific yield literatür bandında; loss_waterfall
  toplamı tutarlı (Σ = brüt−net); deterministik (aynı girdi=aynı çıktı)
- **RK:** MCDA pilot bandı **etkilenmez** (mcda enerji kullanmıyor —
  doğrula); benchmark suite genişler (specific yield çapası eklenir)
- **Mimari:** ağır → worker; lazy+cache (config-hash anahtar);
  heatmap'e **dokunma** (A.3)

### Frontend
- KPI kartları: specific yield, PR%, capacity factor, P50/P90 enerji
- **Aylık üretim** grafiği + **kayıp şelalesi (waterfall)** diyagramı
- Sistem konfig girdileri (tilt/azimut/tracking/bifacial) → re-analiz
- P90 "banka değeri" rozeti + metodoloji linki

---

## FAZ 2 — Finans Motoru (`financial.py` v2) ⭐

> SIKI KONTRAT: girdi = Faz 1 enerji vektörü (P50 + P90 + degradasyon).

### Backend
- `financial.py` v2 (imza genişler: enerji vektörü + finans parametreleri):
  - **LCOE** (reel & nominal): degradasyonlu ömür enerji + iskontolu
    CAPEX/OPEX
  - Borç/özsermaye: gearing, tenor, faiz; **hedef DSCR'a borç sculpting**
    (min/ort DSCR); **borç boyutlama P90 enerjiden**
  - **Yıl-yıl N-yıl nakit akış tablosu**: degradasyonlu gelir −
    eskalasyonlu OPEX − borç servisi − vergi + amortisman → equity CF
  - project IRR, equity IRR, NPV@WACC, basit+iskontolu payback
  - Ülke vergi/teşvik/amortisman (`country_costs.json` şema +alan;
    DEFAULT araştırma değeri, blokaj yok)
  - **Duyarlılık (tornado)** + **Monte-Carlo (sabit seed)** → IRR/NPV/
    DSCR dağılımı
- `_irr_bisection` korunur ama artık **vektör NPV** üzerinden (sabit
  anüite kaldırılır); eski alanlar geri-uyum için bırakılır/maplenir
- **KK:** LCOE bilinen utility-scale bantta; min DSCR borç sculpting'le
  hedefe oturuyor; nakit akış tablosu Σ tutarlı
- **RK:** `test_financial.*` kontrat v2'ye **bilinçli** güncellenir
  (beklenen, regresyon değil — risk kaydı A.7); pilot MCDA **ayrı**,
  kırılmaz
- **Mimari:** deterministik (MC sabit seed); `FinancialResult` v2
  additive; PV→Finans kontratı testle sabitlenir (sözleşme testi)

### Frontend
- Nakit akış tablosu (N-yıl, açılır kolonlar)
- **Tornado** duyarlılık grafiği · **DSCR profil** grafiği
- Bankability KPI kartları: LCOE · equity IRR · project IRR · min DSCR
  · NPV · payback
- Senaryo girdileri: gearing/tenor/faiz/PPA/eskalasyon → re-hesap

---

## FAZ 3 — Şebeke Hosting + Curtailment + Belirsizlik/Provenans

### Backend
- `electrical.grid_check`'i **ana analiz** yoluna bağla (premium-only
  değil); `grid_feasible`/voltaj-yükselmesi MCDA-risk sinyali
- Bağlantı CAPEX **tekleştir** (`financial.py` voltaj-bazlı; `layout.py
  USD_PER_KM_LINE` kaldır)
- Hosting capacity kestirimi (voltaj+mesafe+ülke şebeke gücü) + dağıtım/
  iletim sınıf bayrağı; **curtailment** kestirimi → enerji & finansa
  geri besle
- Provenans/uncertainty manifestosu: katman-başı kaynak/zaman/sürüm/
  fallback/kalite → `job_record`; NASA-POWER son-çare & `wdpa_checked
  =False` → açık düşük-güven bayrağı (sessiz 100 yok)
- Dış API retry/backoff + circuit-breaker
- **KK:** curtailment enerji P50'yi tutarlı düşürür; her sayı kaynak
  etiketli; "doğrulanmadı" sessizce 100 dönmez
- **RK:** curtailment opsiyonel default 0 → eski sayılar korunur;
  benchmark/pilot yeşil

### Frontend
- Şebeke fizibilite rozeti (gerilim yükselmesi %, SCR, feasible Y/N,
  bağlantı kV, curtailment %)
- **Single-line diyagram** görüntüleyici (`single_line.py` çıktısı)
- Her sayıda **güven rozeti** + "Veri Kaynakları & Metodoloji" paneli +
  doğrulanamadı uyarıları

---

## FAZ 4 — EYA Raporu + ESG Genişletme + Geomatik Derinlik

### Backend
- `report.py`: **EYA-seviyesi PDF** (yönetici özeti, metodoloji,
  belirsizlik bütçesi, P50/P90, kayıp şelalesi, duyarlılık, GIS harita,
  nakit akış)
- ESG genişletme: glint&glare ön-ekran, Ramsar/KBA/IBA, sel (HAND),
  su stresi (Aqueduct); soft-block metni i18n
- Geomatik: `horizon_profile` nodata-maske + Dünya eğriliği/kırılma +
  bilineer; ROI gerçek polygon/`area_ha`'dan
- **KK/RK:** rapor üretimi mevcut akışı bozmaz; çevre eklemeleri pilot
  hard/soft bloklarını korur (kategori-bazlı, regresyon kıyas)

### Frontend
- EYA PDF önizleme/indir akışı
- ESG bölümü (CO₂/arazi/su/glint), geomatik ayak-izi + eğim histogramı

---

## B.X Teslim Notları

- **Backend uzmanı:** Faz 0 şema PR'ını **ilk** çıkar (frontend'i açar).
  Sıra: 0 → 1 → 2 katı; 3 paralelleşebilir. Her faz ayrı PR, CI yeşil,
  pilot+benchmark RK kıyası zorunlu, sayı-değiştiren diff Opus-review.
- **Frontend uzmanı:** Faz 0 mock kontrata karşı tüm kart/grafik
  iskeletini kur; backend faz teslim ettikçe gerçek veriye bağla.
  Grafik kütüphanesi kararı Faz 0'da (waterfall+tornado+tablo destekli).
- **Mimar:** her faz girişinde kontrat dondurma + RK kıyas kapısı;
  A.7 risklerini faz başında gözden geçir.
- Bağımlılık özeti: **Şema → (Geomatik+CO₂) → Enerji → Finans →
  Şebeke/Belirsizlik → Rapor/ESG**. Enerji↛Finans kontratı projenin
  bel kemiği — önce o sabitlenir.
