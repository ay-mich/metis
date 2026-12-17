from __future__ import annotations

import ipaddress
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: str = Field(default="postgresql://metis:metis@localhost:5432/metis", repr=False)
    migration_database_url: str = Field(default="", repr=False)
    maintenance_database_url: str = Field(default="", repr=False)
    metis_manage_schema: bool | None = None
    default_org_name: str = "My Engineering Team"
    default_org_slug: str = "default"
    initial_ingest_key: str = Field(default="", repr=False)

    deployment_mode: Literal["local", "shared"] = "local"
    auth_mode: Literal["none", "password", "oidc", "hybrid"] = "none"
    admin_password: str = Field(default="", repr=False)
    dashboard_viewer_password: str = Field(default="", repr=False)
    session_secret: str = Field(default="", repr=False)
    dashboard_session_ttl_seconds: Annotated[int, Field(ge=300, le=86400)] = 28_800

    # OIDC / Google SSO (used when auth_mode is "oidc" or "hybrid")
    oidc_provider_name: str = "Google"
    oidc_issuer_url: str = "https://accounts.google.com"
    oidc_client_id: str = ""
    oidc_client_secret: str = Field(default="", repr=False)
    oidc_allowed_domains: str = ""
    oidc_bootstrap_owner_email: str = ""
    oidc_start_rate_limit_per_min: int = Field(default=30, ge=0, le=10_000)
    oidc_start_global_rate_limit_per_min: int = Field(default=300, ge=0, le=100_000)

    # Independent hosted/cloud toggles (both off by default for self-hosters)
    public_signup_enabled: bool = False
    billing_enabled: bool = False
    operator_emails: str = ""
    max_workspaces_per_user: int = Field(default=5, ge=0, le=100)
    max_pending_invitations_per_workspace: int = Field(default=50, ge=1, le=1000)
    billing_webhook_rate_limit_per_min: int = Field(default=120, ge=0, le=10_000)
    billing_webhook_global_rate_limit_per_min: int = Field(default=600, ge=0, le=100_000)
    stripe_secret_key: str = Field(default="", repr=False)
    stripe_webhook_secret: str = Field(default="", repr=False)
    stripe_price_id_pro: str = ""
    stripe_price_id_team: str = ""

    # Ingestion, streaming broker (Redpanda/Kafka), abuse protection & retention
    ingest_backend: Literal["memory", "redpanda", "kafka"] = "memory"
    metis_run_mode: Literal["all", "edge", "worker"] = "all"
    kafka_bootstrap_servers: str = "redpanda:9092"
    kafka_usage_topic: str = "metis.usage.events"
    kafka_metrics_topic: str = "metis.metrics.points"
    kafka_content_topic: str = "metis.content.captures"
    kafka_dlq_topic: str = "metis.ingest.dlq"
    kafka_usage_partitions: int = 6
    kafka_metrics_partitions: int = 6
    kafka_content_partitions: int = 4
    kafka_dlq_partitions: int = 2
    kafka_replication_factor: int = 1
    kafka_auto_create_topics: bool = True
    kafka_stream_id: str = "default"
    kafka_adopt_existing_stream_topics: bool = False
    kafka_consumer_group: str = "metis-ingest-workers"
    kafka_security_protocol: str = "PLAINTEXT"  # PLAINTEXT | SSL | SASL_PLAINTEXT | SASL_SSL
    kafka_sasl_mechanism: str = ""  # SCRAM-SHA-256 | SCRAM-SHA-512 | PLAIN
    kafka_sasl_username: str = ""
    kafka_sasl_password: str = Field(default="", repr=False)
    metis_stream_signing_secret: str = Field(default="", repr=False)
    metis_stream_previous_signing_secret: str = Field(default="", repr=False)
    kafka_usage_retention_days: int = Field(default=7, ge=1, le=90)
    kafka_metrics_retention_days: int = Field(default=3, ge=1, le=90)
    kafka_content_retention_days: int = Field(default=2, ge=1, le=90)
    kafka_dlq_retention_days: int = Field(default=14, ge=1, le=90)
    stream_batch_max_items: int = Field(default=250, ge=1, le=5000)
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
    ingest_key_rate_limit_per_min: int = Field(default=1200, ge=1, le=100_000)
    ingest_org_rate_limit_per_min: int = Field(default=3000, ge=1, le=1_000_000)
    ingest_org_replay_rate_limit_per_min: int = Field(default=1200, ge=1, le=1_000_000)
    ingest_global_rate_limit_per_min: int = Field(default=6000, ge=1, le=1_000_000)
    ingest_max_concurrent_requests: int = Field(default=16, ge=1, le=256)
    ingest_replay_concurrency_reserve: int = Field(default=4, ge=0, le=128)
    collector_offline_threshold_minutes: int = Field(default=10, ge=1, le=1440)
    ingest_body_timeout_seconds: float = Field(default=10.0, ge=1.0, le=120.0)
    ingest_max_events_per_request: int = Field(default=5000, ge=1, le=100_000)
    ingest_key_cache_ttl_seconds: float = Field(default=10.0, ge=0.0, le=60.0)
    ingest_key_lifetime_days: int = Field(default=90, ge=1, le=3650)
    ingest_max_event_age_days: int = Field(default=90, ge=1, le=3650)
    ingest_max_event_future_seconds: int = Field(default=600, ge=1, le=3600)
    ingest_lock_key_team: bool = False
    trusted_proxy_cidrs: str = ""
    security_event_retention_days: int = Field(default=30, ge=1, le=3650)
    platform_telemetry_retention_days: int = Field(default=90, ge=1, le=3650)
    audit_log_retention_days: int = Field(default=365, ge=1, le=3650)
    retention_days: int = 90
    partition_months_ahead: int = 2

    # UI / Onboarding / Demo / Observability
    public_url: str = "http://localhost:8000"
    static_dir: str = ""
    metis_demo_mode: bool = False
    log_format: Literal["text", "json"] = "text"
    metrics_enabled: bool = False
    cloudwatch_pipeline_scope: str = ""
    metis_telemetry_enabled: bool | None = None
    metis_telemetry_endpoint: str = "https://us.i.posthog.com/i/v0/e/"
    metis_telemetry_posthog_key: str = Field(
        default="phc_ApaGKTKsGVVej8w7JyrLzo4u6DyPEd3xhREPSq6CbAcc", repr=False
    )

    @field_validator("metis_telemetry_enabled", mode="before")
    @classmethod
    def _empty_telemetry_flag_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("metis_telemetry_endpoint", "metis_telemetry_posthog_key", mode="before")
    @classmethod
    def _strip_telemetry_strings(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("metis_telemetry_endpoint")
    @classmethod
    def _validate_telemetry_endpoint(cls, value: str) -> str:
        if not value:
            return ""
        try:
            url = urlsplit(value)
        except ValueError:
            raise ValueError("METIS_TELEMETRY_ENDPOINT must be an HTTPS URL") from None
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("METIS_TELEMETRY_ENDPOINT must be an HTTPS URL")
        return value

    @field_validator("ingest_backend", "metis_run_mode", mode="before")
    @classmethod
    def _normalize_runtime_mode(cls, value: str) -> str:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def _validate_trusted_proxies(cls, value: str) -> str:
        networks = [
            ipaddress.ip_network(entry.strip())
            for entry in value.split(",")
            if entry.strip()
        ]
        if len(networks) > 32 or any(network.prefixlen == 0 for network in networks):
            raise ValueError("TRUSTED_PROXY_CIDRS must contain up to 32 explicit proxy networks")
        return ",".join(str(network) for network in networks)

    @field_validator("default_org_slug")
    @classmethod
    def _live_slug(cls, value: str) -> str:
        slug = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", slug) or slug == "demo":
            raise ValueError("DEFAULT_ORG_SLUG must be a valid live workspace slug")
        return slug

    @field_validator("public_url")
    @classmethod
    def _public_origin(cls, value: str) -> str:
        message = "PUBLIC_URL must be an HTTP or HTTPS origin"
        try:
            url = urlsplit(value)
            specified_port = url.port
        except ValueError:
            raise ValueError(message) from None
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or not re.fullmatch(r"[A-Za-z0-9.\[\]:-]+", url.netloc)
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or not re.fullmatch(r"https?://[A-Za-z0-9.\[\]:-]+/?", value)
            or specified_port == 0
        ):
            raise ValueError(message)
        default_port = 443 if url.scheme == "https" else 80
        port = f":{specified_port}" if specified_port not in (None, default_port) else ""
        hostname = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
        return f"{url.scheme}://{hostname}{port}"

    @model_validator(mode="after")
    def _dashboard_security(self) -> Settings:
        if self.metis_run_mode == "worker":
            return self
        if self.deployment_mode == "shared" and (
            self.auth_mode not in ("password", "oidc", "hybrid")
            or not self.public_url.startswith("https://")
        ):
            raise ValueError("Shared deployment requires authentication and HTTPS PUBLIC_URL")
        passwords: list[str] = []
        if self.auth_mode in ("password", "hybrid"):
            passwords.append(self.admin_password)
            if self.dashboard_viewer_password:
                passwords.append(self.dashboard_viewer_password)
            for password in passwords:
                if len(password.encode()) < 16 or len(password) > 1024 or len(set(password)) < 8:
                    raise ValueError("Dashboard passwords must be varied, at least 16 bytes and at most 1,024 characters")
        if self.auth_mode in ("oidc", "hybrid"):
            if not self.oidc_client_id.strip() or not self.oidc_client_secret.strip():
                raise ValueError("OIDC authentication requires OIDC_CLIENT_ID and OIDC_CLIENT_SECRET")
            if not self.oidc_issuer_url.startswith("https://"):
                raise ValueError("OIDC_ISSUER_URL must use HTTPS")
        if self.public_signup_enabled and self.auth_mode not in ("oidc", "hybrid"):
            raise ValueError("PUBLIC_SIGNUP_ENABLED requires OIDC authentication")
        if self.auth_mode in ("password", "oidc", "hybrid") and (
            len(self.session_secret.encode()) < 32
            or len(set(self.session_secret)) < 16
            or self.session_secret == "metis-local-dev-secret-change-me"
            or len({self.session_secret, *passwords}) != len(passwords) + 1
        ):
            raise ValueError("SESSION_SECRET must be random and different from dashboard passwords")
        if self.billing_enabled and (
            not self.stripe_secret_key.strip() or not self.stripe_webhook_secret.strip()
        ):
            raise ValueError("BILLING_ENABLED requires STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET")
        return self

    @model_validator(mode="after")
    def validate_stream_security(self) -> Settings:
        stream_enabled = (
            self.metis_run_mode == "worker" or self.ingest_backend.lower() in ("redpanda", "kafka")
        )
        if stream_enabled and self.deployment_mode == "shared" and (
            self.kafka_security_protocol.upper() != "SASL_SSL"
            or not self.kafka_sasl_mechanism
            or not self.kafka_sasl_username
            or not self.kafka_sasl_password
            or self.kafka_auto_create_topics
            or not self.metis_stream_signing_secret
        ):
            raise ValueError("Shared streaming requires SASL_SSL, pre-provisioned topics, and a signing secret")
        secrets = (
            self.metis_stream_signing_secret, self.metis_stream_previous_signing_secret
        )
        if any(
            len(secret.encode()) < 32 or len(set(secret)) < 16
            or secret in (
                self.session_secret,
                self.admin_password,
                self.dashboard_viewer_password,
                self.kafka_sasl_password,
            )
            for secret in secrets if secret
        ) or (secrets[1] and (not secrets[0] or secrets[0] == secrets[1])):
            raise ValueError("Stream signing secrets must be random and distinct")
        return self


settings = Settings()
