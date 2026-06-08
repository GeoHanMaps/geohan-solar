# GeoHan v2 — Vizyon & Mimari Yol Haritası

> **Tarih:** 2026-06-03
> **Durum:** Hizalama dokümanı (kod henüz değişmedi). Onay sonrası fazlara bölünerek uygulanacak.
> **Amaç:** Mevcut analiz motorunu KORUYARAK, üstüne hızlı + güvenilir + görsel olarak etkileyici bir teslimat katmanı kurmak. Bu bir yeniden-yazım (rewrite) DEĞİL; deneyim ve veri katmanı sertleştirmesidir.

---

## 0. Neden Bu Doküman?

Mevcut ürün ile hayal edilen ürün arasında hissedilen uçurum üç somut soruna dayanıyor:

1. **Yavaşlık** — alan çizilince dakikalarca bekleniyor.
2. **Güvensizlik** — yasaklı bölgeler her açılışta değişiyor, doğruluğu belirsiz.
3. **Cilasızlık** — sonuç "her yerde biraz renk" gibi; profesyonel/etkileyici değil.

**Kök neden mimari çürüklük değil:** analiz çekirdeği (GEE terrain, 13-pilotla kalibre MCDA, finansal motor) sağlam ve değerli. Eksik olan, bu çekirdeğin üstündeki **hızlı + deterministik teslimat katmanı.** Üç sorunun da ortak kaynağı: **çalışma anında canlı, senkron dış-API (Overpass/GEE) çağrısı.**

---

## 1. Ürün Vizyonu (Hedef Deneyim)

Kullanıcı bir alan çizdiğinde:

1. **Yükleme ekranı** açılır, **yaklaşık süre** gösterir ("~25 sn").
2. Arka planda skor + finansal + layout hesaplanır.
3. Sonuç: kapatılan alana **maksimum verimli GES'in görsel kurulumu** — paneller, trafoya bağlantı hattı, gerçek bir santral simülasyonu (gelip giden kamyonlar, elektrik akışı görüntüsü).
4. **Yakından/uzaktan tutarlı, kaliteli görsel.**
5. **Rapor "şıkır şıkır"** — temiz PDF, tutarlı hesaplamalar.

**Yasaklı bölgeler:** tasdik edilmiş, **sabit, değişmeyen**, otoritatif bir katman. Her açılışta birebir aynı.

**İlk pazar:** TR + Avrupa + Ortadoğu — **kusursuz.** Geri kalan dünya: best-effort / aşamalı.

---

## 2. Temel Mimari Karar: Çalışma Anında Overpass'ı Bırak

Bugünkü kriz (overpass-api.de'nin sunucu IP'mizi bloklaması) tek bir gerçeği netleştirdi: **canlı Overpass'a bağımlılık hem yavaşlığın hem güvensizliğin hem ban'ın kaynağı.**

### Karar
> **İhtiyacımız olan OSM verisini bir kez süzüp KENDİ veritabanımıza (PostGIS) yaz; periyodik tazele. Çalışma anında dış-Overpass'a dokunma.**

Süzülen seyrek katmanlar (trafolar, korunan alanlar, askeri, havalimanı, yollar) **küçüktür** — full Overpass değil. VPS'e (33 GB boş) rahat sığar.

### Bu tek karar üç sorunu birden çözer
- **Hız:** çalışma anı = kendi DB'mizden sorgu = anında. Overpass beklemesi yok.
- **Sabitlik:** yasaklı bölgeler bizim tasdik ettiğimiz sabit katmandan gelir → her açılışta aynı, flicker/partial yok.
- **Ban biter:** çalışma anında public Overpass'a hiç dokunmayız.

---

## 3. Yasaklı Bölge Katmanı (Global, Sabit, Otoritatif)

Üç parçadan oluşur; üçü de global çekilebilir:

| Katman | Kaynak | Global? | Boyut / Yöntem |
|---|---|---|---|
| **Korunan alanlar** | **WDPA** (UNEP-WCMC) | ✅ Tek global indirme, aylık güncellenir | ~1.5 GB, baked PostGIS |
| **Askeri + havalimanı** | OSM (`military`, `aeroway`) süzülmüş | ✅ | Birkaç yüz MB, baked PostGIS |
| **Eğim + sert arazi örtüsü** | GEE (DEM + ESA WorldCover) | ✅ Anlık, GEE banlı DEĞİL | Depolama yok, on-demand + cache |

**Sonuç:** Yasaklı bölgeler **gün 1'den global** olabilir (WDPA zaten global+küçük, OSM-süzülmüş küçük, eğim/arazi GEE'den anlık). Bu, istenen "tasdik edilmiş, değişmeyen" katman.

### Güncel tutma (kullanıcının sorusu)
Tazeliği çalışma-anından **ayır**:
- Katman **versiyonlu**; zamanlanmış işle (ör. 3 ayda bir, WDPA için aylık) sıfırdan üretilir.
- İki tazeleme arasında **donmuş** → kullanıcı hep aynı sabit haritayı görür.
- Korunan alanlar/arazi ay-yıl ölçeğinde değişir → periyodik refresh yeterli.
- **Güncelleme = bakım penceresi** ("LoL patch" mantığı): "Bakım var, ~15 dk" duyurusu → siteyi kapat → yeni veri versiyonunu yükle → aç. Zero-downtime gerekmez.

### Ağır işlem nerede?
Global OSM süzme ve WDPA işleme **VPS'te DEĞİL** — büyük extract'ler lokalde/geçici makinede işlenir, **sadece küçük süzülmüş sonuç** VPS'e yüklenir. Canlıda hep hafif veri.

---

## 4. Skor / Heatmap Motoru (Bölgesel Başlar)

Yasaklı katmandan ayrı, daha ağır maliyet:
- GEE rasterları (terrain, GHI downscale) + trafo mesafesi + MCDA + finansal.
- **İlk pazar TR + Avrupa + Ortadoğu** için trafo/yol dataseti baked PostGIS'e alınır → grid mesafesi anlık, Overpass'sız.
- Heatmap üretimi: bölge bazlı **cache + tile**; tekrar sorgular anlık.
- Genişleme: yeni bölge = yeni baked extract + cache; motor aynı.

---

## 5. Simülasyon & Görsel Katmanı (Cila)

Yapı taşları mevcut, kalite eksik:
- `app/services/layout.py` — optimal panel yerleşimini zaten hesaplıyor.
- `frontend/solar-simulation.js` — kamyon/enerji/para animasyon iskeleti var.

**Yapılacak (frontend zanaatı):**
1. Alan çizilince **yükleme ekranı + tahmini süre**.
2. Kapatılan alana **max-verimli GES'in görsel kurulumu** (layout.py çıktısı → panel dizilimi render).
3. **Trafoya bağlantı hattı** + elektrik akışı animasyonu.
4. Gelip giden kamyonlar, inşa animasyonu — yakından/uzaktan tutarlı.
5. **Rapor PDF cilası** — tutarlı sayılar, temiz tasarım.

> Dürüst beklenti: bu katman **günlerle değil haftalarla** ölçülür. Ama sıfırdan değil, mevcut iskelet üzerine.

---

## 6. Ne Kalıyor / Ne Değişiyor

**KALIYOR (değerli çekirdek — dokunma):**
- GEE terrain + GHI downscale pipeline
- MCDA (13-pilot kalibre ağırlıklar)
- Finansal motor (arazi satış + çatı mahsuplaşma ayrımı dahil — bkz. son fix)
- Auth / kredi / Celery / Postgres altyapısı
- Ödeme araştırması (Paddle + İyzico)

**DEĞİŞİYOR (teslimat katmanı):**
- Canlı Overpass → baked PostGIS veri katmanı
- Canlı-recompute yasak maske → sabit versiyonlu otoritatif katman
- Senkron yavaş harita → cache/tile + async + yükleme ekranı
- İskelet animasyon → profesyonel simülasyon görseli

**YAPILMIYOR:**
- ❌ Sıfırdan yeniden yazım. (Çekirdeği atıp aynı zor parçaları yeniden kurmak + aynı dış-API sorunlarına yeniden çarpmak.)

---

## 7. Fazlar & Süre Tahmini

| Faz | İçerik | Tahmini Süre | Sonuç |
|---|---|---|---|
| **Faz 0 — Acil** | Overpass ban'ı atlat: `max_query_area_size` fix + osmnx cache + IPv4 + çoklu-endpoint fallback. Siteyi geçici ayağa kaldır. | ~yarım gün | Canlı tekrar çalışır |
| **Faz 1 — Yasak katman (global)** | WDPA + OSM-süzülmüş (askeri/havalimanı) → baked PostGIS. Frontend sabit katmandan okur. Bakım-penceresi refresh job. | ~3-5 gün | Yasaklı bölgeler global, sabit, anlık |
| **Faz 2 — Skor motoru (TR+AB+ME)** | Trafo/yol baked extract → grid mesafesi anlık. Heatmap cache/tile. | ~4-6 gün | Alan çizimi hızlı, Overpass'sız |
| **Faz 3 — Simülasyon UX** | Yükleme ekranı + ETA, optimal layout render, trafo bağlantı + elektrik akışı, kamyon/inşa animasyonu. | ~1.5-2 hafta | "Uçan frontend" |
| **Faz 4 — Rapor cilası** | PDF tasarımı, hesap tutarlılığı denetimi. | ~3-5 gün | "Şıkır şıkır rapor" |

> Süreler tek-geliştirici, odaklı çalışma varsayımı; paralel/yardımcı ile kısalır.

---

## 8. Açık Kararlar (Onay Bekleyen)

1. **Faz 0 hemen mi?** Ban'ı atlatıp siteyi geçici ayağa kaldıralım mı, yoksa doğrudan Faz 1'e mi geçelim (site bir süre kapalı kalır)?
2. **Bölge önceliği:** TR + Avrupa + Ortadoğu sırası doğru mu? İlk hangi ülke seti baked olsun?
3. **VPS büyütme:** Mevcut 4 GB / 2 vCPU yeterli görünüyor (baked veri küçük), ama Faz 3 build/render için geçici büyütme gerekebilir. İzliyoruz.
4. **WDPA lisans/atıf:** WDPA kullanımında atıf zorunluluğu var (UNEP-WCMC) — rapor/footer'a eklenecek.

---

## 9. Bugünkü Olayla Bağlantı

Bu yol haritası, 2026-06-03 Overpass IP-ban olayının (bkz. `incident_overpass_ip_ban` belleği) kalıcı çözümüdür: **çalışma anında public Overpass'a bağımlılığı tamamen kaldırarak** hem bugünkü krizi hem de yavaşlık/güvensizlik sorunlarını aynı mimari kararla kapatır.
