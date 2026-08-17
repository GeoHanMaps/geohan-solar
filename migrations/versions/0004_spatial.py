"""enable postgis + baked spatial layers

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-08

Faz 1 — "baked" yasaklı/altyapı katmanı. Çalışma anında canlı Overpass'ı
bırakıp, off-VPS süzülmüş veriyi kendi PostGIS'imizden sunmak için şema:

  - forbidden_vectors : seyrek yasak poligonlar (WDPA korunan alan + askeri).
                        Yoğun LC/eğim RASTER olarak baked (bu tabloda DEĞİL).
  - substations       : OSM power=substation noktaları (keşif + en-yakın).
  - baked_meta        : her katman/bölge için kaynak tarihi + tazeleme zamanı
                        (sürüm/atıf takibi, "bakım penceresi" bilgisi).

GeoAlchemy2 bağımlılığı EKLENMEDİ — geometry kolonları + GiST index ham SQL
ile kuruluyor (sorgu katmanı app/services/baked.py da ham ST_ SQL kullanır).
"""
from __future__ import annotations

from alembic import op


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.execute(
        """
        CREATE TABLE forbidden_vectors (
            id           BIGSERIAL PRIMARY KEY,
            kind         TEXT NOT NULL,                 -- 'wdpa' | 'military'
            reason       TEXT NOT NULL,
            country_code TEXT,                          -- NULL = global (WDPA)
            block_type   TEXT NOT NULL DEFAULT 'hard',
            geom         geometry(MultiPolygon, 4326) NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_forbidden_vectors_geom "
        "ON forbidden_vectors USING GIST (geom)"
    )
    op.execute(
        "CREATE INDEX ix_forbidden_vectors_cc "
        "ON forbidden_vectors (country_code)"
    )

    op.execute(
        """
        CREATE TABLE substations (
            id     BIGSERIAL PRIMARY KEY,
            kv     DOUBLE PRECISION,                    -- NULL = voltage bilinmiyor
            name   TEXT,
            geom   geometry(Point, 4326) NOT NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_substations_geom "
        "ON substations USING GIST (geom)"
    )

    op.execute(
        """
        CREATE TABLE baked_meta (
            layer        TEXT NOT NULL,                 -- 'forbidden_vectors' | 'substations' | 'terrain_raster'
            region       TEXT NOT NULL,                 -- 'turkey' | 'europe' | 'middle-east' | 'global'
            source_date  DATE,
            refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (layer, region)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS baked_meta")
    op.execute("DROP INDEX IF EXISTS ix_substations_geom")
    op.execute("DROP TABLE IF EXISTS substations")
    op.execute("DROP INDEX IF EXISTS ix_forbidden_vectors_cc")
    op.execute("DROP INDEX IF EXISTS ix_forbidden_vectors_geom")
    op.execute("DROP TABLE IF EXISTS forbidden_vectors")
    # PostGIS extension'ı bırakmıyoruz — başka şeyler kullanıyor olabilir.
