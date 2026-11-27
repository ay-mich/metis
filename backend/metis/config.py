from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://metis:metis@localhost:5432/metis"
    default_org_name: str = "My Engineering Team"
    default_org_slug: str = "default"
    initial_ingest_key: str = ""

    # Dashboard auth: 'none' or 'password'
    auth_mode: str = "none"
    admin_password: str = ""
    session_secret: str = "metis-local-dev-secret-change-me"

    # Ingestion, abuse protection & retention
    ingest_queue_size: int = 10_000
    ingest_batch_size: int = 500
    ingest_flush_interval_sec: float = 2.0
    ingest_max_body_bytes: int = 2 * 1024 * 1024  # 2 MB (raw and decompressed)
    ingest_rate_limit_per_min: int = 300  # per-IP sliding window
    retention_days: int = 90
    partition_months_ahead: int = 2

    # UI / Onboarding / Demo
    public_url: str = "http://localhost:8000"
    static_dir: str = ""
    metis_demo_mode: bool = False


settings = Settings()
