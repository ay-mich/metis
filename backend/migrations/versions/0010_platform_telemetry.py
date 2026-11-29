"""Add Metis platform self-observability tables (auth, HTTP bandwidth, pipeline, DLQ, snapshots)."""

from alembic import op

revision = "0010_platform_telemetry"
down_revision = "0009_stream_replay_tracking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE platform_auth_events (
            id              BIGSERIAL PRIMARY KEY,
            org_id          UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            occurred_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            event_type      TEXT NOT NULL,
            actor           TEXT NOT NULL DEFAULT 'admin',
            client_ip       TEXT NOT NULL DEFAULT 'unknown',
            user_agent      TEXT,
            auth_mode       TEXT NOT NULL DEFAULT 'none',
            failure_reason  TEXT
        );

        CREATE INDEX idx_platform_auth_events_org_time
            ON platform_auth_events (org_id, occurred_at DESC);

        CREATE INDEX idx_platform_auth_events_org_type_time
            ON platform_auth_events (org_id, event_type, occurred_at DESC);

        CREATE TABLE platform_http_hourly (
            org_id              UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            bucket_hour         TIMESTAMPTZ NOT NULL,
            route_group         TEXT NOT NULL,
            request_count       BIGINT NOT NULL DEFAULT 0,
            status_2xx          BIGINT NOT NULL DEFAULT 0,
            status_4xx          BIGINT NOT NULL DEFAULT 0,
            status_5xx          BIGINT NOT NULL DEFAULT 0,
            bytes_in            BIGINT NOT NULL DEFAULT 0,
            bytes_out           BIGINT NOT NULL DEFAULT 0,
            total_duration_ms   BIGINT NOT NULL DEFAULT 0,
            max_duration_ms     INTEGER NOT NULL DEFAULT 0,
            rate_limited_count  BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (org_id, bucket_hour, route_group)
        );

        CREATE INDEX idx_platform_http_hourly_org_hour
            ON platform_http_hourly (org_id, bucket_hour DESC);

        CREATE TABLE platform_pipeline_hourly (
            org_id                  UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            bucket_hour             TIMESTAMPTZ NOT NULL,
            ingest_backend          TEXT NOT NULL DEFAULT 'memory',
            messages_received       BIGINT NOT NULL DEFAULT 0,
            messages_published      BIGINT NOT NULL DEFAULT 0,
            messages_consumed       BIGINT NOT NULL DEFAULT 0,
            messages_deduplicated   BIGINT NOT NULL DEFAULT 0,
            dlq_count               BIGINT NOT NULL DEFAULT 0,
            publish_timeouts        BIGINT NOT NULL DEFAULT 0,
            offset_commit_failures  BIGINT NOT NULL DEFAULT 0,
            flush_batches           BIGINT NOT NULL DEFAULT 0,
            flush_errors            BIGINT NOT NULL DEFAULT 0,
            total_flush_ms          BIGINT NOT NULL DEFAULT 0,
            max_flush_ms            INTEGER NOT NULL DEFAULT 0,
            max_queue_depth         INTEGER NOT NULL DEFAULT 0,
            max_lag_sec             DOUBLE PRECISION NOT NULL DEFAULT 0,
            PRIMARY KEY (org_id, bucket_hour, ingest_backend)
        );

        CREATE INDEX idx_platform_pipeline_hourly_org_hour
            ON platform_pipeline_hourly (org_id, bucket_hour DESC);

        CREATE TABLE platform_dlq_events (
            id                  BIGSERIAL PRIMARY KEY,
            org_id              UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            occurred_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            source_topic        TEXT NOT NULL DEFAULT 'otlp',
            source_partition    INTEGER NOT NULL DEFAULT 0,
            source_offset       BIGINT NOT NULL DEFAULT 0,
            error_type          TEXT NOT NULL,
            signal              TEXT NOT NULL DEFAULT 'stream',
            payload_bytes       INTEGER NOT NULL DEFAULT 0,
            payload_omitted     BOOLEAN NOT NULL DEFAULT TRUE,
            status              TEXT NOT NULL DEFAULT 'quarantined'
        );

        CREATE INDEX idx_platform_dlq_events_org_time
            ON platform_dlq_events (org_id, occurred_at DESC);

        CREATE INDEX idx_platform_dlq_events_org_status_time
            ON platform_dlq_events (org_id, status, occurred_at DESC);

        CREATE TABLE platform_instance_snapshots (
            id                  BIGSERIAL PRIMARY KEY,
            org_id              UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            captured_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            process_uptime_sec  BIGINT NOT NULL DEFAULT 0,
            memory_rss_mb       DOUBLE PRECISION NOT NULL DEFAULT 0,
            cpu_user_sec        DOUBLE PRECISION NOT NULL DEFAULT 0,
            cpu_sys_sec         DOUBLE PRECISION NOT NULL DEFAULT 0,
            db_pool_size        INTEGER NOT NULL DEFAULT 0,
            db_pool_free        INTEGER NOT NULL DEFAULT 0,
            db_pool_max         INTEGER NOT NULL DEFAULT 0,
            db_ping_ms          DOUBLE PRECISION NOT NULL DEFAULT 0,
            queue_depth         INTEGER NOT NULL DEFAULT 0,
            queue_capacity      INTEGER NOT NULL DEFAULT 0,
            stream_connected    BOOLEAN NOT NULL DEFAULT FALSE,
            worker_state        TEXT NOT NULL DEFAULT 'idle',
            db_size_bytes       BIGINT NOT NULL DEFAULT 0
        );

        CREATE INDEX idx_platform_instance_snapshots_org_time
            ON platform_instance_snapshots (org_id, captured_at DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS platform_instance_snapshots;
        DROP TABLE IF EXISTS platform_dlq_events;
        DROP TABLE IF EXISTS platform_pipeline_hourly;
        DROP TABLE IF EXISTS platform_http_hourly;
        DROP TABLE IF EXISTS platform_auth_events;
        """
    )
