import json
import warnings
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_SECRET = "change-me-in-production-use-a-random-32-byte-hex"
# Known-weak admin password — surfaces a warning at import. Rotate on the
# server with `openssl rand -hex 32` and set ADMIN_PASSWORD in .env.
_WEAK_ADMIN_PASSWORDS = {"geohan2024", "admin", "password", "changeme"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gee_project: str = "geohan-solar"
    # Service Account JSON path — varsa OAuth yerine bu kullanılır (kalıcı kimlik)
    ee_service_account_key: str = ""
    nasa_power_url: str = "https://power.larc.nasa.gov/api/temporal/climatology/point"
    pvgis_url: str = "https://re.jrc.ec.europa.eu/api/v5_2/MRcalc"
    tcmb_url: str = "https://www.tcmb.gov.tr/kurlar/today.xml"

    kwh_price_tl: float = 4.20
    # YEKA GES-2024 Türkiye referansı: $1.26-1.4M/MW — orta değer kullanıldı
    investment_per_mw_usd: float = 1_100_000
    performance_ratio: float = 0.80

    # Solar kaynakları
    open_meteo_archive_url: str = "https://archive-api.open-meteo.com/v1/archive"
    cams_ads_url: str = "https://ads.atmosphere.copernicus.eu/api"
    nsrdb_url: str = "https://developer.nrel.gov/api/solar/solar_resource/v1.json"

    # API key'ler — .env'den okunur, boşsa kaynak atlanır
    cams_key: str = ""
    nsrdb_key: str = ""
    nsrdb_email: str = ""
    anthropic_api_key: str = ""

    # Cache TTL (gün)
    cache_ttl_solar_days: float = 30.0
    cache_ttl_osm_days: float = 7.0
    cache_ttl_downscale_days: float = 180.0

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"

    # PostgreSQL (Sprint 9 — credits)
    # Boş bırakılırsa DB-bağımlı endpoint'ler kullanılamaz; mevcut akış etkilenmez.
    database_url: str = ""

    # JWT auth
    secret_key: str = _DEFAULT_SECRET
    api_username: str = "admin"
    api_password: str = "geohan2024"
    access_token_expire_minutes: int = 1440
    # Legacy admin login is restricted to localhost by default — operators
    # SSH-tunnel to the box (`ssh -L 8000:localhost:8000`) to grab a token.
    # Setting this to false re-opens the legacy behaviour (dev convenience).
    admin_login_require_localhost: bool = True

    # CORS — virgülle ayrılmış string ("*" veya "https://a.com,https://b.com")
    # veya JSON array (["*"]) olarak .env'de verilebilir
    cors_origins: list[str] = ["*"]

    # TrustedHostMiddleware allowed_hosts — CORS'tan AYRI tutulur. Boş
    # bırakılırsa cors_origins'ten türetilir (geriye dönük uyum); her
    # durumda healthcheck/SSL-terminator iç host'ları daima eklenir
    # (bkz. main.py _ALWAYS_TRUSTED_HOSTS) → healthcheck-400 footgun'ı
    # yapısal olarak ortadan kalkar, CORS'a localhost sokmaya gerek yok.
    trusted_hosts: list[str] = []

    @field_validator("cors_origins", "trusted_hosts", mode="before")
    @classmethod
    def _parse_csv_or_json(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            if v.startswith("["):
                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    # Rate limiting (istek/dakika)
    rate_limit_analyses: str = "10/minute"
    rate_limit_default: str = "60/minute"

    # WDPA / Yasal coğrafi kısıt
    cache_ttl_wdpa_days: float = 30.0
    wdpa_search_radius_m: int = 30_000   # OSM Overpass arama yarıçapı (m)
    wdpa_buffer_km: float = 1.0          # Korunan alan yakınlık buffer (km) → soft block
    protected_planet_token: str = ""     # Protected Planet API v3 token; boşsa API atlanır

    # Heatmap COG depolama dizini
    maps_data_dir: str = "data/maps"
    # Heatmap raster/constraint dosyaları bu kadar gün sonra silinir.
    # Dayanıklı metadata (stats, params) job_records'ta kalır; ağır raster
    # yeniden üretilebilir → bounded disk + yetim dosya temizliği.
    maps_retention_days: int = 14

    # Production modunda OpenAPI docs kapalı
    debug: bool = False


settings = Settings()

if settings.secret_key == _DEFAULT_SECRET:
    warnings.warn(
        "SECRET_KEY varsayılan değerde — .env dosyasında değiştirin: "
        "python -c \"import secrets; print(secrets.token_hex(32))\"",
        stacklevel=1,
    )

if settings.api_password.lower() in _WEAK_ADMIN_PASSWORDS:
    warnings.warn(
        "API_PASSWORD zayıf bir varsayılan değerde — admin token sızarsa "
        "GES analiz quota'sı ve API maliyetleri kötüye kullanılabilir. "
        "Sunucuda rotate edin: "
        "echo \"API_PASSWORD=$(openssl rand -hex 32)\" >> .env",
        stacklevel=1,
    )

# ─── osmnx global ayarı ───────────────────────────────────────────────────────
# osmnx 2.x Overpass yanıtını cache/ klasörüne yazar; prod container'da bu
# dizin yazılamaz (uid 999) → her features_from_bbox PermissionError ile
# patlıyordu (trafo + WDPA/askeri katmanı sessizce ölü). HTTP cache'i kapat —
# tekrar-bbox performansı zaten servis seviyesi cache.py ile sağlanır. Her
# osm servisi (grid/access/legal/constraints) bu modülü import eder, dolayısıyla
# API ve worker'da ilk osmnx çağrısından önce uygulanır.
try:
    import osmnx as _ox

    _ox.settings.use_cache = False
    # Trafo araması 100 km yarıçap kullanır → ~40.000 km² bbox. osmnx varsayılan
    # max_query_area_size 2.500 km² olduğundan sorgu 16 alt-sorguya bölünüp her
    # biri ayrı Overpass isteği (+rate-limit beklemesi) ile dakikalarca sürüyordu
    # → harita üretimi (5-nokta IDW) ve analiz takılıyordu. Trafo/koruma gibi
    # SEYREK tag sorguları tek büyük bbox'ta hızlı döner; bölmeyi kapat (tek istek).
    _ox.settings.max_query_area_size = 5e10   # 50.000 km² (100 km yarıçap güvenli marj)
except Exception:                     # osmnx yoksa/değiştiyse koddan düşme
    pass
