# GeoHan Solar-Intelligence — Profesyonel/Bankable Seviye Yol Haritası

> Beyin fırtınası + planlama dokümanı (2026-05-19). Enerji sistemleri mühendisi
> gözüyle: "ne eklersek bu araç bir oyuncak/tarama aracı olmaktan çıkıp
> yatırımcı–EPC–kreditör masasına konulabilir bir ön-fizibilite / teknik
> due-diligence aracı olur?" Sadece madde madde. Karar verilen kalemler
> ayrı sprint spec'ine bölünecek.

---

## 0. Dürüst Teşhis — Şu An Neredeyiz (mühendis bakışı)

**Olgun olan (gerçekten iyi):**
- GIS/MCDA katmanı: 8 kriter, SLSQP+AHP kalibre, 13 pilot regresyon
- Kısıt motoru: WDPA/askeri/LC/eğim maskesi, ülke kural motoru
- Şebeke keşfi + gerçek yol-rotalı mesafe (Sprint 12–13)
- EPC elektriksel katman: single-line, pandapower yük-akışı (Sprint 11)
- Portal/altyapı: kredi sistemi, job persistence, CI/CD, deploy

**Profesyonel seviyeye en uzak olan (asıl problem burası):**
- 🔴 **Enerji üretim modeli tarama-seviyesi, mühendislik-seviyesi DEĞİL.**
  `capacity.py`: `annual_gwh = ghi × MW × 1000 × performance_ratio` —
  **tek sabit PR katsayısı**. 8760 saatlik simülasyon yok, POA
  transpozisyonu yok, sıcaklık derate yok, eğim/azimut optimizasyonu yok,
  kayıp diyagramı yok, yıllara göre degradasyon yok. Bu, bir yatırım
  raporunun **kalbi** ve şu an en zayıf halka.
- 🔴 **Finansal model basit anüite.** `_irr_bisection` 25 yıl **sabit**
  nakit akışı varsayıyor. LCOE yok, borç/özsermaye yok, DSCR yok,
  yıl-yıl nakit akış tablosu yok, vergi/amortisman/teşvik yok, P90 ile
  borç boyutlama yok, duyarlılık/Monte-Carlo yok.
- 🟠 Belirsizlik/güven (uncertainty) hiçbir yerde nicel değil — "bankable"
  raporun olmazsa-olmazı P50/P90 ve ölçüm belirsizliğidir.
- 🟠 Şebeke yalnız "mesafe" — bağlantı kapasitesi/curtailment/grid-code yok.
- 🟠 Depolama (BESS), hibrit, ESG/parlama, jeoteknik ekran yok.

**Tek cümlelik özet:** GIS/skor/portal katmanı profesyonel; **enerji
fiziği ve finans mühendisliği tarama-seviyesi.** "Site bulucu"yu
"bankable ön-fizibilite aracı"na çeviren tam olarak bu iki eksendir.

---

## 1. Bankable Enerji Üretim Çekirdeği  ⭐ EN YÜKSEK ÖNCELİK

> Hedef: tek sabit PR → tam fiziksel 8760 simülasyon. Çıktı dili
> mühendis/yatırımcı diline geçer: specific yield, PR, capacity factor.

- **pvlib `ModelChain` ile 8760 saatlik simülasyon** (zaten `pvlib`
  bağımlılıkta — sadece tarama-seviyesi kullanılıyor)
- Işınım ayrıştırma: GHI → DNI/DHI (Erbs / DISC / DIRINT)
- **POA transpozisyonu** (Perez) — tilt + azimut + tracker geometrisi
- **Hücre sıcaklığı modeli** (Faiman/SAPM/PVsyst) — meteo'dan ortam
  sıcaklığı + rüzgâr çekilmeli (şu an çekilmiyor)
- **Sıcaklık kaybı** — sıcak iklimde yıllık %5–9 fark yaratır, modelde yok
- **Tracker: gerçek-izleme + backtracking algoritması** (GCR'a bağlı);
  şu an sabit `yield_factor=1.20` katsayı — kaba
- **Bifasiyal arka-yüz modeli** (pvfactors / view-factor): albedo,
  yükseklik, GCR, bifaciality; şu an sadece verimlilik artışı (sahte)
- **DC/AC oranı (ILR) ve inverter clipping eğrisi** — siteye göre
  ekonomik-optimal ILR (şu an sabit 1.2)
- **Kayıp dökümü / "loss waterfall" diyagramı** (PVsyst tarzı, bankable
  raporun imzası): ufuk+yakın gölgeleme → IAM → soiling → spektral →
  sıcaklık → LID/mismatch/kalite → DC ohmik → MPPT/inverter → clipping →
  AC ohmik → trafo → yardımcı tüketim → şebeke uygunluğu → curtailment
- **Degradasyon modeli**: yıl-1 LID (~%1–2) + yıllık doğrusal %0.4–0.7
  → 25–30 yıl üretim profili (finansın girdisi)
- **Soiling modeli** — siteye özel (çöl/kurak vs ılıman) + temizlik
  takvimi optimizasyonu
- **Kar kaybı** (yüksek enlem/rakım), **spektral + IAM** düzeltmeleri
- **Ufuk gölgeleme zaman-serisi** — DEM'den ufuk var, 8760'a entegre et
  (şu an skor olarak; üretime girmiyor)
- **TMY + enerji-seviyesinde P50/P75/P90/P99**: yıllar-arası
  değişkenlik ⊕ model belirsizliği (karelerin toplamı) → **enerji P90
  borç boyutlamada kullanılır**. Şu an P50/P90 sadece GHI'de (Sprint 10-F)
- Çıktı metrikleri: **specific yield (kWh/kWp/yıl), PR (%), capacity
  factor (%), net/brüt üretim** — sektör bu dili konuşur, "skor" değil

## 2. Proje Finans Motoru  ⭐ İKİNCİ ÖNCELİK

> Hedef tablosu: yatırımcı/kreditör. Anüite → tam proje finansmanı.

- **LCOE** (seviyelendirilmiş enerji maliyeti) — enerji yatırım kararının
  *tek en önemli sayısı*, şu an hiç hesaplanmıyor (reel & nominal,
  degradasyonlu üretimle)
- **Borç/özsermaye yapısı**: gearing, tenor, faiz; borç sculpting
- **DSCR** (min/ort) hedefiyle borç boyutlama; **P90 ile borç servisi**
- **Yıl-yıl 25–30 yıl nakit akış tablosu**: gelir (degradasyonlu) − OPEX
  (eskalasyonlu) − borç servisi − vergi + amortisman → özsermaye nakdi
- **Levered vs unlevered IRR, özsermaye IRR, NPV@WACC**, basit + iskontolu
  geri ödeme
- **Vergi / amortisman / teşvik modeli** ülke-bazlı: hızlandırılmış
  amortisman, ITC/feed-in/CfD/ihale (auction) şemaları
- **Duyarlılık & tornado** analizi: IRR'ın PPA, CAPEX, verim, faiz,
  degradasyona hassasiyeti
- **Monte-Carlo risk simülasyonu**: girdi dağılımlarından NPV/IRR
  olasılık dağılımı (P50/P90 girdiler)
- **PPA yapıları**: merchant vs sözleşmeli, fiyat eskalasyonu,
  curtailment riski
- **Para birimi/enflasyon**: yerel-para gelir vs USD finansman
  (TR/Afrika için kritik — `get_usd_tl` var ama statik kullanılıyor)

## 3. Tasarım Optimizasyon & Senaryo Motoru

> "Bu sahada en iyi ne kurulur?" — şu an kullanıcı teknoloji seçiyor;
> araç optimize etmiyor.

- **Otomatik tilt/azimut optimizasyonu** (maks. specific yield veya
  min LCOE)
- **GCR ⇄ specific yield ⇄ arazi kullanımı** ödünleşim optimizasyonu
- **ILR (DC/AC) ekonomik-optimal** noktası (clipping geri-kazanım vs
  inverter maliyeti)
- **Teknoloji karşılaştırma matrisi**: sabit / SAT / DAT / bifasiyal —
  aynı sahada LCOE & özsermaye-IRR yan yana
- **Senaryo motoru**: kullanıcı amacı seçer (min LCOE / maks IRR /
  maks MWh/ha) → sistem konfigürasyonu önerir
- Modül/inverter/tracker **gerçek ekipman kütüphanesi** (CEC/Sandia DB) —
  `config/equipment.json` var, fiziksel modele bağlanmıyor

## 4. Şebeke Entegrasyonu & Depolama (BESS/Hibrit)

> Pazar yönü; en yüksek katma değerli "yeni ürün" adayı.

- **Şebeke hosting capacity / bağlantı fizibilitesi** — trafoda kapasite
  var mı? Şu an yalnız mesafe
- **Curtailment tahmini** — sıkışıklık kaynaklı enerji kaybı (özellikle
  uzak yüksek-kaynak sahalar için kritik)
- **Bağlantı gerilim seviyesi seçimi + derin/sığ takviye maliyeti**
- **Grid-code uyum ekranı**: reaktif güç kabiliyeti, LVRT/HVRT, frekans
  yanıtı
- pandapower zaten var → genişlet: kısa-devre, N-1, fider boyunca
  gerilim yükselmesi doğrulaması
- **BESS boyutlama & dispatch**: güç/enerji boyutu, round-trip verim,
  augmentation; kullanım: arbitraj, firming, peak-shaving, kapasite,
   yan hizmetler
- **Solar+BESS co-location**: DC-coupled clipping geri-kazanımı,
  ILR aşırı-boyutlama ekonomisi, ek gelir akışı modeli
- **Hibrit** (PV+rüzgâr+BESS) ortak-bağlantı — umbrella vizyonuna kapı

## 5. ESG / Çevresel & İzin (finans kapısı + regülasyon)

- **Parlama & yansıma (glint & glare)** analizi — havaalanı/karayolu
  yakını; çoğu ülkede zorunlu izin kalemi
- **Önlenen CO₂** — şebeke emisyon faktörü × üretim → tCO₂/yıl (ESG raporu)
- **Arazi kullanımı / agrivoltaik** potansiyeli
- **Biyoçeşitlilik/tür ekranı** — WDPA poligonun ötesi
- **Su-enerji nexus** (temizlik suyu), toz, sıcaklık ekstremleri
- **Görsel etki / viewshed**, sosyal: arazi mülkiyeti, nüfus yakınlığı

## 6. Jeoteknik / İnşai Ön-Ekran (CAPEX doğruluğu)

- **Sel riski** (HAND / sel katmanı), **sismik** (PGA), don derinliği
- **Toprak taşıma / erozyon** ekranı
- **Hafriyat cut/fill hacmi** DEM'den → arazi düzleme CAPEX'i
  (şu an lojistik var ama earthworks yok)
- **Yapısal yük**: rüzgâr/kar yükü (tracker/sabit yapı seçimine girdi)
- İnşaat lojistiği: liman mesafesi, yol ağırlık limiti, şantiye sahası

## 7. Ürün / Çıktı Kalitesi (profesyonel "his")

- **EYA-seviyesi bankable PDF**: yönetici özeti, metodoloji, belirsizlik
  bütçesi, P50/P90, kayıp diyagramı, duyarlılık, GIS haritaları
- **İnteraktif dashboard**: aylık üretim, kayıp şelalesi, nakit akış,
  tornado grafikleri
- **Portföy/karşılaştırma modu** — N sahayı yatırım portföyü olarak sırala
- **Veri provenansı & güven skoru** — her sayı kaynak + belirsizlik
  etiketli (güven/bankability için kritik)
- **Yayımlanmış metodoloji whitepaper** — profesyonellerde kredibilite
- **Gerçek santral validasyonu genişlet** (gerçek footprint'le) +
  yayımla — Sprint 9'da başladı, çapayı çoğalt

---

## 8. Önerilen Fazlama (enerji-mühendisi öncelik sırası)

| Sprint | Tema | Neden bu sıra |
|---|---|---|
| **15** | **Bankable Enerji Üretim Çekirdeği** (Bölüm 1) | Tek başına aracı oyuncak→kredibil yapar; finansın girdisi |
| **16** | **Proje Finans Motoru** (Bölüm 2) | 15'in çıktısı (P50/P90, degradasyon profili) girdi; LCOE/DSCR |
| **17** | **Tasarım Optimizasyon & Senaryo** (Bölüm 3) | 15+16 hazır olunca "en iyi konfig" anlamlı |
| **18** | **Şebeke & BESS** (Bölüm 4) | Bağımsız yüksek-değer modül; hibrit kapısı |
| **19** | **Bankable Rapor + ESG + Jeoteknik** (Bölüm 5–7) | Algı + finans/regülasyon kapısı; en son cila |
| Yatay | Belirsizlik & veri-provenansı her yerde; portföy modu | Tüm sprintlere serpiştirilir |

**Mimari ilkeler (mevcut kararlarla tutarlı):**
- `capacity.calculate` MW tek-kaynak kalır; **enerji (GWh) yeni
  `yield.py`'ye taşınır** — MW/ha fiziği [[feedback_mw_ha_physics]]
  korunur, dokunulmaz
- Yeni ağır hesap (8760, Monte-Carlo) **lazy + disk-cache + graceful
  degrade** (mevcut `cache.py`/`routing.py` deseni)
- Dış veriye blokaj yok — standart/araştırma varsayılanıyla başla
  ([[feedback_no_external_data_blocker]])
- Pilot regresyon (13 saha) + gerçek-santral benchmark kırılmaz; yeni
  enerji modeli **önce mevcut PR'a kalibre** edilip sonra açılır

---

## 9. Kullanıcıya Karar Çatalları (beyin fırtınası — tartışılacak)

- **Başlangıç noktası:** Sprint 15 (enerji çekirdeği) mi, yoksa hızlı
  kazanım olarak önce LCOE+nakit-akış tablosu (Sprint 16'nın bir
  dilimi) mi? — Mühendis önerisi: **15 önce** (16'nın doğru girdisi
  buradan gelir; yanlış üretimle doğru finans olmaz)
- **Derinlik:** pvlib ModelChain tam mı, yoksa kademeli mi (önce
  sıcaklık+POA+degradasyon, sonra bifasiyal/tracker/clipping)?
- **BESS:** ayrı premium modül (ek kredi) mü, analizin parçası mı?
- **Ekipman kütüphanesi:** jenerik araştırma-temelli mi, gerçek
  ticari modül/inverter DB (CEC/Sandia) mi?
- **Doğrulama:** metodolojiyi yayımlayıp 3. parti bağımsız EYA ile
  kıyas (kredibilite sıçraması) yapalım mı?
