# GeoHan Solar-Intelligence — Disiplinler-Arası Uzman Değerlendirme Raporları

> Hazırlık tarihi: 2026-05-19. Canlı kod tabanı incelenerek hazırlandı
> (`terrain.py`, `solar.py`, `capacity.py`, `financial.py`, `grid.py`,
> `electrical.py`, `legal.py`, `layout.py`, `mcda.py`, `tasks.py`).
> Alıcılar: **Backend geliştirici · Frontend geliştirici · Yazılım mimarı**.
> Her rol raporu: *Mevcut Durum → Genel Görüş → Yapılması Gerekenler
> (Backend / Frontend / Mimari ayrımıyla)*.

## Yönetici Özeti (3 cümle)

- GIS/skor/portal katmanı olgun; **enerji fiziği ve finans mühendisliği
  hâlâ tarama-seviyesi** — aracı "bankable" yapmayan asıl iki eksen bu.
- Üç enine kesen sorun: (1) belirsizlik/güven hiçbir çıktıda nicel değil,
  (2) veri-soyağacı (provenans) izlenmiyor, (3) tek-sabit-katsayı
  fizik modelleri (`performance_ratio`, clipping eğrisi, IRR anüitesi).
- Acil öncelik sırası: **Fotovoltaik (enerji çekirdeği) → Finans (LCOE/DSCR)
  → Veri (belirsizlik+provenans) → Elektrik/Şebeke → Geomatik → Çevre.**

---

# 1) Geomatik Mühendisi Raporu

## Mevcut Durum (kod kanıtlı)
- DEM = **Copernicus DEM GLO-30** (`terrain.py:13`), arazi örtüsü = ESA
  WorldCover v200 — modern, doğru tercih ✓
- Slope `ee.Terrain.slope` + `reduceRegion` ortalama & p10/p50/p90,
  `scale=30`, **`maxPixels=1e6`** (`terrain.py:18-22`)
- Otomatik UTM zone: `int((lon+180)/6)+1`, hemisfer ayrımı (`grid.py:72`,
  `legal.py:65`, `layout.py:81`) ✓; raster alan EPSG:4326'da `cos(lat)`
  düzeltmeli (`tasks.py:250-252`) ✓
- Ufuk profili (`terrain.py:60-133`): GLO-30 `sampleRectangle`, 36 azimut,
  ışın-izleme

## Genel Görüş
- **Temel sağlam ama 3 ölçüm hatası var:**
  1. 🔴 **Bakı (aspect) aritmetik ortalaması yanlış** (`terrain.py:24-27`):
     aspect dairesel bir büyüklük; 350° ve 10°'nin aritmetik ortalaması
     180° (tam ters yön) çıkar. Doğrusu `atan2(mean(sin), mean(cos))`.
     `baki` skorunu (%3) ve `downscale` POA düzeltmesini bozar.
  2. 🔴 **Sabit 3 km yarıçap** (`terrain.analyse radius_m=3000`): gerçek
     parsel/`area_ha` dikkate alınmıyor → 50 ha bir parsel 36 km²'lik
     kutuda ortalanıyor, yerel eğim/örtü yıkanıyor (temsil sorunu).
  3. 🟠 **`horizon_profile` `defaultValue=0`** (`terrain.py:90-95`):
     eksik pikseli deniz seviyesi sayar → yapay ufuk; piksel boyutu
     transform'dan değil `R*2/max(rows,cols)` ile yaklaşık; ışın
     en-yakın-piksel yuvarlamayla (aliasing); Dünya eğriliği/atmosferik
     kırılma düzeltmesi yok.
- 🟠 `slope_p90_pct` hesaplanıyor ama `tasks.py` yalnız `slope_mean_pct`
  kullanıyor → p90 eğim derate'i / risk sinyali kayboluyor.
- 🟠 `maxPixels=1e6` büyük ROI'de **sessiz kırpma** riski (GEE varsayılan
  hata fırlatır; burada düşük tavan + `bestEffort` yok).
- Veri-doğruluğu metadatası (DEM tarih, konumsal belirsizlik, örnekleme
  ayak-izi) hiçbir çıktıda yok — profesyonel GIS teslimatında zorunlu.

## Yapılması Gerekenler
- **Backend:**
  - `terrain.analyse` bakı → dairesel ortalama (`atan2`); birim test ekle
  - Örnekleme ROI'sini gerçek polygon/`area_ha`'dan türet (sabit 3 km'yi
    parametreleştir); nokta analizinde min/maks tavan
  - `slope_p90_pct`'i `capacity`/`mcda`'ya risk bandı olarak taşı
  - `horizon_profile`: `defaultValue` yerine nodata maskesi, piksel
    boyutunu `sampleRectangle` geotransform'undan al, Dünya eğriliği
    (`d²/2R`) + standart kırılma (0.13) düzeltmesi, ışın boyunca bilineer
    örnekleme; azimut çözünürlüğü ≥ her 5°
  - `reduceRegion` → `maxPixels` yükselt + `bestEffort`/scale denetimi
- **Frontend:**
  - Haritada **örnekleme ayak-izini** (gerçek ROI poligonu) göster
  - Eğim histogramı (ortalama vs p90) ve bakı gül-diyagramı paneli
  - "DEM: Copernicus GLO-30 · ESA WC v200 · tarih" veri-rozet etiketi
- **Mimari:**
  - Çıktı şemasına `geo_provenance` bloğu (dem_source, dem_date,
    sampling_radius_m, utm_epsg, positional_uncertainty_m)
  - Bakı/ROI değişimi MCDA skorunu kaydırır → pilot regresyon (13 saha)
    önce-sonra kıyas zorunlu; sayı-değiştiren diff Opus-review

---

# 2) Fotovoltaik Mühendisi Raporu  ⭐ EN KRİTİK

## Mevcut Durum (kod kanıtlı)
- Üretim modeli (`capacity.py:46`): tek satır
  `annual_gwh = ghi × MW × 1000 × settings.performance_ratio / 1e6`
  → **tek sabit PR katsayısı**
- GHI hattı (`solar.py`) gerçekten iyi: çok-kaynak (CAMS/NSRDB/PVGIS/
  Open-Meteo/NASA), TMY 2013–2022, CAMS/Open-Meteo'da **gerçek empirical
  P50/P90**, diğerlerinde CV=%7 kestirim; bölge-bazlı routing; 30g cache
- `downscale.terrain_correction` GHI'yi bakı/ufuk ile kısmen düzeltiyor
- pvlib **requirements'ta var ama enerji için kullanılmıyor**

## Genel Görüş
- 🔴 **Bu, ürünün en zayıf ve en kritik halkası.** GHI tedariği
  bankable-yakın; ama GHI→enerji dönüşümü tarama-seviyesi:
  - 8760 saatlik simülasyon yok; DNI/DHI ayrıştırma yok; **POA
    transpozisyonu yok** (tilt/azimut/tracker geometrisi enerjiye girmiyor)
  - **Sıcaklık kaybı yok** (sıcak iklimde yıllık %5–9 hata); ortam
    sıcaklığı/rüzgâr hiç çekilmiyor
  - Bifasiyal = sadece verimlilik artışı (`PANEL_CFG eff=0.24`) — arka-yüz
    fiziği yok; tracker = sabit `yield_factor` 1.20/1.35 + kaba eğim cezası
  - Soiling/spektral/IAM/kar/LID/mismatch/availability yok
  - **Degradasyon yok** → finans 25 yıl sabit üretim varsayıyor (çifte hata)
  - Çıktıda **specific yield (kWh/kWp), PR%, capacity factor yok** — sektör
    bu dili konuşur; "skor" yatırımcıya bir şey ifade etmez
- P50/P90 yalnız **GHI seviyesinde**; bankability **enerji** P90 ister
  (yıllararası değişkenlik ⊕ model belirsizliği, kareler toplamı)

## Yapılması Gerekenler
- **Backend:**
  - Yeni `app/services/yield.py`: **pvlib `ModelChain` 8760** — Erbs/DISC
    ayrıştırma → Perez transpozisyon → IAM → hücre sıcaklığı (Faiman/
    PVsyst) → DC model → inverter+gerçek clipping → AC/kablo/trafo kaybı
  - Bifasiyal: `pvfactors`/infinite-sheds arka-yüz + albedo (LC/uydu)
  - Tracker: gerçek-izleme + **backtracking** algoritması (GCR'a bağlı)
  - `solar.py`'a ortam sıcaklığı + rüzgâr (Open-Meteo aynı endpoint)
  - **Enerji-seviyesi P50/P90/P99**; yıl-1 LID + yıllık doğrusal
    degradasyon → 25/30 yıl üretim vektörü (finansın girdisi)
  - PVsyst-tarzı **kayıp şelalesi** çıktısı; aylık üretim profili
  - `capacity.calculate` MW **tek kaynak kalır, dokunulmaz** (MW/ha fiziği
    korunur — Karapınar 0.614 çapası); enerji `capacity`'den `yield`'e taşınır
  - Yeni modeli **önce mevcut PR'a kalibre et**, sonra aç; pilot+benchmark yeşil
- **Frontend:**
  - KPI kartları: specific yield, PR%, capacity factor, P50/P90 enerji
  - Aylık üretim grafiği + **kayıp şelalesi (waterfall)** diyagramı
  - Tilt/azimut/tracker girdileri + "P90 (banka)" rozeti
- **Mimari:**
  - `EnergyYield` şeması; `tasks.py` Faz-2'ye `yield` adımı (terrain/solar
    sonrası, deterministik, ağsız)
  - pvlib ağır → worker'da, lazy + disk-cache (`cache.py` deseni);
    heatmap için hücre-başı tam 8760 pahalı → tipik-yıl/aylık ara model
    veya raster için hızlandırılmış yol (mimari karar)

---

# 3) Elektrik / Şebeke Mühendisi Raporu

## Mevcut Durum (kod kanıtlı)
- `electrical.py` tarama için **iyi**: string boyutlama (Voc-soğuk/
  Vmp-sıcak pencereleri), inverter seçimi, gerçek DC/AC, IEC kablo kesiti
  + paralel run + %vdrop, trafo kVA+kayıp, **koruma koordinasyonu**
  (DC sigorta/AC kesici/MV röle), `equipment.json` gerçek datasheet
- `grid_check`: **pandapower** yük-akışı (POC gerilim yükselmesi) +
  kısa-devre, analitik fallback ✓
- `grid.py`: OSM `power=substation` → düz-çizgi prefiltre → **gerçek yol
  rotası** (Sprint 13) ✓

## Genel Görüş
- 🟠 **Kablo segment uzunlukları temsilî sabit** (`_L_DC_STRING_M=120`,
  `_L_AC_LV=150`, `_L_MV=500` — `electrical.py:25-28`) → kayıp/CAPEX
  nominal, gerçek layout geometrisinden değil (Faz 4.4 TODO)
- 🟠 **Her yerde PF≈1 kabulü** → reaktif güç yok, grid-code reaktif
  kabiliyet (Q@POC), LVRT/HVRT, harmonik yok
- 🔴 **Şebeke gücü gerçek veri değil, voltaj sınıfından tahmin**
  (`_grid_strength_mva` eşik tablosu) → `grid_feasible` zayıf temelli
- 🔴 **OSM trafo voltajı çoğu yerde boş** → `min_grid_kv` filtresi
  atlanıyor (`grid.py:187-189`: kv None ise filtre yok) → dağıtım
  trafosu utility santral için "uygun" sayılabilir; hosting capacity yok
- 🟠 **Bağlantı CAPEX iki ayrı yerde**: `layout.py USD_PER_KM_LINE=250_000`
  vs `financial._grid_connection_cost_usd` (voltaj-bazlı `grid_cost_per_km`)
  → tutarsızlık riski
- 🟠 `grid_check` yalnız **premium layout** yolunda çalışıyor; ana analiz
  skoru şebeke bağlanabilirliğini hiç görmüyor
- Curtailment / sıkışıklık modellemesi yok

## Yapılması Gerekenler
- **Backend:**
  - Bağlantı CAPEX'i **tek kaynağa** indir (`financial.py` voltaj-bazlı);
    `layout.py` sabitini kaldır
  - `grid_check` sonucunu **ana analiz** akışına bağla (MCDA/risk
    sinyali); premium'a hapsetme
  - OSM kv yoksa muhafazakâr varsayım + "dağıtım/iletim?" sınıf bayrağı;
    hosting-capacity kestirimi (voltaj + mesafe + ülke şebeke gücü)
  - Reaktif güç / grid-code modülü: Q@POC kabiliyeti, PF aralığı,
    ülke-bazlı LVRT zarfı (`equipment.json`/`country` config, blokaj yok)
  - Curtailment kestirimi (uzaklık+şebeke gücü proxy) → enerji & finans
  - Faz 4.4: kablo segmentlerini gerçek layout geometrisinden al
- **Frontend:**
  - **Single-line diyagram** görüntüleyici (`single_line.py` çıktısı)
  - Şebeke fizibilite rozeti: gerilim yükselmesi %, SCR, feasible Y/N,
    bağlantı gerilim seviyesi, curtailment %
- **Mimari:**
  - `grid_check` nerede koşar (pandapower ağır; **pandas<3 pin'i
    pandapower zorunluluğu** — kırma); worker + cache + şema
  - Utility-sağlanan fault MVA / hosting override alanı (config; dış veri
    beklemeden DEFAULT'la başla — [[feedback_no_external_data_blocker]])

---

# 4) Veri Bilimci / Veri Mühendisi Raporu

## Mevcut Durum (kod kanıtlı)
- `tasks.py` Faz-1 `ThreadPoolExecutor(5)` paralel I/O (terrain/solar/
  grid/access/wdpa) ✓; `cache.py` dosya-bazlı `round(lat,3)≈111m`,
  graceful degradation desenleri ✓
- MCDA kalibrasyonu: SLSQP + AHP (CR=0.008), 13 pilot regresyon testi ✓
- `solar.py` kaynak + `p90_method` döndürüyor; `legal`/`grid`/`terrain`
  `*_checked` bayrakları var

## Genel Görüş
- 🔴 **Belirsizlik hiçbir nihai çıktıya yayılmıyor.** Yalnız GHI P50/P90
  var; skor/kapasite/IRR'da güven aralığı yok. `CV=0.07` sabiti basit.
- 🔴 **Veri soyağacı (lineage) izlenmiyor:** hangi DEM tile, hangi CAMS
  koşusu, ne zaman çekildi, kaçıncı fallback seviyesi → analiz
  tekrarlanabilir değil. `wdpa_checked=False` veya NASA-POWER son-çare
  **sessizce** yüksek skora dönüşüyor (kalite sinyali yok).
- 🟠 MCDA ağırlıkları **yalnız 13 pilot**'tan; out-of-sample / çapraz
  doğrulama raporlanmıyor (overfit riski; pilot testleri regresyonu
  koruyor ama genelleme kanıtı yok)
- 🟠 Yer-gerçeği yalnız **1 doğrulanmış santral** (Karapınar); üretim
  (GWh) validasyonu yok — sadece MW/ha
- 🟠 Gözlemlenebilirlik yok: fallback oranı, kaynak karışımı, cache-hit,
  hata oranı metrikleri / drift tespiti yok
- 🟠 Dış API'lerde retry/backoff/circuit-breaker yok (Overpass 90s,
  Open-Meteo 10-yıl tek istek)

## Yapılması Gerekenler
- **Backend:**
  - **Belirsizlik yayılımı**: anahtar girdilerde (GHI P50/σ, eğim, maliyet)
    Monte-Carlo → skor & IRR dağılımı (P50/P90), güven bandı
  - Analiz başına **provenans manifestosu**: katman başına kaynak, çekim
    zamanı, dataset sürümü (WorldCover v200, CopDEM, CAMS yılları),
    çözünürlük, fallback seviyesi, kalite bayrağı → `job_record`'a yaz
  - Kaynak-kalite skoru: NASA-POWER son-çare / `wdpa_checked=False` →
    açık "düşük güven" bayrağı (sessiz 100 yok)
  - Dış API retry/exponential-backoff + circuit-breaker; idempotent cache
- **Veri bilimi:**
  - MCDA için out-of-sample / k-fold; metodolojiyi belgele
  - Yer-gerçeği setini genişlet (enerji + MW/ha, gerçek footprint)
- **Frontend:**
  - Her sayının yanında **güven rozeti** (kaynak + belirsizlik)
  - "Veri Kaynakları & Metodoloji" paneli; doğrulanamadı uyarıları
- **Mimari:**
  - Provenans/uncertainty şema bloğu (tüm rollerce paylaşılır)
  - Metrik/telemetri hattı (fallback oranı, kaynak mix) → dashboard
  - Ölçek büyüyünce spatial cache → PostGIS (Sprint 9'da ertelendi);
    şimdilik dosya-cache yeterli, kararı belgele

---

# 5) Finans Mühendisi Raporu  ⭐ İKİNCİ KRİTİK

## Mevcut Durum (kod kanıtlı)
- `financial.calculate`: yatırım = EPC(MW×$/MW) + şebeke + lojistik;
  gelir = GWh×PPA; OPEX = MW×$/MW/yıl; net = gelir−OPEX
- IRR = `_irr_bisection` → **25 yıl SABİT nakit akışlı anüite** üzerinden
  (`financial.py:102-135`); `payback = yatırım / net`
- `country_costs.json` EPC/PPA/OPEX/grid/diesel parametrize ✓
- `financing_rate` yükleniyor ama IRR'da **kullanılmıyor** (sadece dönülüyor)

## Genel Görüş
- 🔴 **LCOE yok** — enerji yatırım kararının *tek en önemli sayısı* hiç
  hesaplanmıyor
- 🔴 IRR sabit anüite → degradasyon yokluğu IRR'ı **şişiriyor**, kaldıraç
  yokluğu **düşürüyor** (aynı anda iki yönlü hata) — bankable değil
- 🔴 Yok: borç/özsermaye, DSCR, levered/equity IRR, NPV@WACC, yıl-yıl
  nakit akış tablosu, OPEX/PPA eskalasyonu, enflasyon, vergi, amortisman,
  teşvik (ITC/FiT/CfD/auction), P90 ile borç boyutlama, duyarlılık,
  Monte-Carlo, geliştirme maliyeti/contingency, terminal değer
- 🟠 PPA sabit (eskalasyon yok); `usd_tl` (TCMB) yalnız TL gösterimi —
  kur/enflasyon riski modellenmiyor

## Yapılması Gerekenler
- **Backend:**
  - **LCOE** (reel & nominal) — degradasyonlu ömür-boyu enerji + iskontolu
    OPEX/CAPEX
  - Tam proje finansmanı: gearing, tenor, faiz, **hedef DSCR'a borç
    sculpting** (min/ort DSCR), levered equity IRR, unlevered IRR,
    NPV@WACC, basit+iskontolu geri ödeme
  - **Yıl-yıl 25/30 yıl nakit akış tablosu**: degradasyonlu enerji
    (PV mühendisinin vektöründen) − eskalasyonlu OPEX − borç servisi −
    vergi + amortisman → özsermaye nakdi
  - Ülke vergi/teşvik/amortisman alanları (`country_costs.json` şema
    genişletme; hızlandırılmış amortisman, kurumlar vergisi, FiT/CfD)
  - **Duyarlılık (tornado) + Monte-Carlo** (yield P50/σ, CAPEX, PPA,
    faiz, degradasyon) → IRR/NPV/DSCR dağılımı; **borç P90 enerjiden**
  - Bankability KPI'ları: LCOE, equity IRR, project IRR, min DSCR, NPV
- **Frontend:**
  - Nakit akış tablosu, **tornado** grafiği, DSCR profil grafiği
  - KPI kartları; senaryo girdileri (gearing/tenor/faiz/PPA)
- **Mimari:**
  - `financial.calculate` imzası genişler (enerji vektörü + finans
    parametreleri gerekir) → `FinancialResult` şema genişletme
  - PV mühendisi (Bölüm 2) ile **kontrat**: enerji P50/P90 vektörü
    finansın girdisidir → Sprint sırası 2 → 5 bağımlı; deterministik kalır

---

# 6) Çevre Mühendisi Raporu

## Mevcut Durum (kod kanıtlı)
- `legal.py`: ESA LC global hard-block (su/kar/sulak/mangrov) + ülke
  `forbidden_lc`/`max_slope`/`soft_block_lc` + **WDPA** (OSM
  `protected_area`, IUCN Ia–IV hard / V–VI soft, buffer km) + **askeri**
  (OSM); Protected Planet API fallback; graceful (`wdpa_checked=False`)
- `constraints.py`: viewport-canlı yasak maskesi (Sprint 14)

## Genel Görüş
- 🟠 **Ağ başarısızsa `wdpa_checked=False` → ceza yok = iyimser**:
  korunan alan "doğrulanamadı" sessizce skor 100'e gidiyor (yanlış-temiz
  çevresel risk)
- 🟠 WDPA yalnız OSM (kapsama dağınık); Protected Planet sadece fallback
  + token gerekli; **Ramsar/KBA/IBA/IUCN tür-aralığı/GFW orman-kaybı yok**
- 🔴 **Önlenen CO₂ / GHG metriği hiç yok** — bugün standart ESG/finans
  kapısı ve eklemesi kolay (enerji × ülke şebeke emisyon faktörü)
- 🟠 **Glint & glare (parlama) yok** — havaalanı/karayolu yakını çoğu
  ülkede zorunlu izin kalemi
- 🟠 Sel riski, su stresi (temizlik suyu — kurak sahada kritik), birincil
  tarım arazisi nüansı, agrivoltaik, sosyal (yerleşime mesafe) yok
- 🟠 Soft-block metni tüm ülkeler için Türkçe "ÇED Yönetmeliği"
  (`legal.py:362`) — lokalizasyon hatası

## Yapılması Gerekenler
- **Backend:**
  - **Önlenen CO₂/yıl** = enerji × ülke şebeke emisyon faktörü
    (config dataset) — *yüksek değer, düşük efor, ilk yapılacak*
  - `wdpa_checked=False` → sessiz 100 yerine açık "doğrulanmamış —
    çevresel risk" bayrağı
  - Korunan/biyoçeşitlilik genişlet: Ramsar, KBA/IBA, IUCN tür-aralığı,
    GFW orman-kaybı; kategori-bazlı buffer
  - Glint & glare ön-ekran (havaalanı/karayolu mesafesi → bayrak)
  - Sel (HAND/hazard) + su stresi (WRI Aqueduct) → çevre + finans OPEX
  - Soft-block gerekçe metnini i18n (ülke-bazlı; TR ÇED genelleme değil)
- **Frontend:**
  - **ESG bölümü**: CO₂ önlenen, arazi kullanımı, su; çevre kısıt katman
    detayı; glint/glare + "doğrulanmadı" uyarıları
- **Mimari:**
  - ESG/çevre metrik şeması; hesap lat/lon-bazlı → `tasks.py` Faz-1
    paralel fazına eklenebilir (terrain'den bağımsız)
  - Yeni veri setleri config-driven; dış veri beklemeden DEFAULT'la
    başla ([[feedback_no_external_data_blocker]])

---

# 7) Konsolide Görev Matrisi (üç ekibe net dağıtım)

| Tema | Backend | Frontend | Mimar |
|---|---|---|---|
| Enerji çekirdeği (yield.py, pvlib) | ⭐⭐⭐ | ⭐⭐ (grafik/KPI) | ⭐⭐ (şema, worker, cache) |
| Finans motoru (LCOE/DSCR/MC) | ⭐⭐⭐ | ⭐⭐ (tablo/tornado) | ⭐⭐ (şema, kontrat) |
| Belirsizlik + provenans | ⭐⭐⭐ | ⭐⭐ (rozet/panel) | ⭐⭐⭐ (paylaşılan şema) |
| Elektrik/şebeke (hosting, CAPEX tekleştir) | ⭐⭐ | ⭐⭐ (SLD viewer) | ⭐⭐ (pandapower yeri) |
| Geomatik düzeltmeler (aspect/ROI/horizon) | ⭐⭐ | ⭐ (ayak-izi) | ⭐ (provenans) |
| Çevre/ESG (CO₂, glint, sel) | ⭐⭐ | ⭐ (ESG bölümü) | ⭐ (şema, paralel faz) |

## Tüm Ekipler İçin Bağlayıcı Mimari İlkeler
- `capacity.calculate` MW **tek kaynak — dokunulmaz** (Karapınar 0.614
  fiziği korunur, [[feedback_mw_ha_physics]])
- Yeni ağır hesap: **lazy + disk-cache + graceful degrade** (`cache.py`/
  `routing.py` deseni); deterministik (ağsız) çekirdek tercih
- Pilot regresyon (13 saha) + gerçek-santral benchmark **kırılmaz**;
  sayı-değiştiren her diff önce-sonra kıyas + Opus-review
- Türkçe config JSON daima `encoding="utf-8"` ile oku (Windows tuzağı)
- `pandapower` → `pandas<3` zorunlu; pin'i kırma
- Dış/3.-parti veri **işi bloklamaz** — standart/araştırma varsayılanıyla
  başla, gelirse config'e ekle ([[feedback_no_external_data_blocker]])
- Sprint bağımlılığı: **2 (enerji) → 5 (finans)** kontratlı; önce enerji
  vektörü, sonra doğru finans
