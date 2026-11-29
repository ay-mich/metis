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

    # Ingestion, streaming broker (Redpanda/Kafka), abuse protection & retention
    ingest_backend: str = "memory"  # 'memory' | 'redpanda' | 'kafka'
    metis_run_mode: str = "all"  # 'all' | 'edge' | 'worker'
    kafka_bootstrap_servers: str = "redpanda:9092"
    kafka_events_topic: str = "metis.otlp.events"
    kafka_dlq_topic: str = "metis.otlp.dlq"
    kafka_events_partitions: int = 6
    kafka_dlq_partitions: int = 2
    kafka_replication_factor: int = 1
    kafka_auto_create_topics: bool = True
    kafka_stream_id: str = "default"
    kafka_consumer_group: str = "metis-ingest-workers"
    kafka_security_protocol: str = "PLAINTEXT"  # PLAINTEXT | SSL | SASL_PLAINTEXT | SASL_SSL
    kafka_sasl_mechanism: str = ""  # SCRAM-SHA-256 | SCRAM-SHA-512 | PLAIN
    kafka_sasl_username: str = ""
    kafka_sasl_password: str = ""
    stream_max_retries: int = 3
    stream_publish_timeout_sec: float = 5.0
    stream_max_inflight_publishes: int = 100
    stream_replay_retention_days: int = 30
    worker_shutdown_timeout_sec: float = 15.0
    worker_health_port: int = 8001
    worker_stall_threshold_sec: float = 120.0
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
