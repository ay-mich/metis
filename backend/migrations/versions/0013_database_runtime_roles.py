"""Separate dashboard, ingestion worker, and schema-owner database privileges."""

from alembic import op

revision = "0013_database_runtime_roles"
down_revision = "0012_ingest_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metis_edge_runtime') THEN
                CREATE ROLE metis_edge_runtime NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metis_worker_runtime') THEN
                CREATE ROLE metis_worker_runtime NOLOGIN;
            END IF;
            EXECUTE format(
                'GRANT USAGE ON SCHEMA %I TO metis_edge_runtime, metis_worker_runtime',
                current_schema()
            );
        END $$;

        GRANT SELECT ON model_pricing, api_events, tool_events,
            activity_metrics, daily_user_stats, audit_logs,
            platform_auth_events, platform_dlq_events, platform_instance_snapshots
            TO metis_edge_runtime;
        GRANT SELECT, INSERT, UPDATE ON organizations, seats, ingest_keys,
            ingest_key_daily_stats, platform_http_hourly, platform_pipeline_hourly
            TO metis_edge_runtime;
        GRANT INSERT ON audit_logs, platform_auth_events, platform_dlq_events,
            platform_instance_snapshots TO metis_edge_runtime;
        GRANT UPDATE (status) ON platform_dlq_events TO metis_edge_runtime;
        GRANT SELECT, INSERT, DELETE ON dashboard_sessions TO metis_edge_runtime;
        GRANT USAGE ON SEQUENCE platform_auth_events_id_seq, platform_dlq_events_id_seq,
            platform_instance_snapshots_id_seq TO metis_edge_runtime;

        GRANT SELECT (id, slug) ON organizations TO metis_worker_runtime;
        GRANT SELECT ON model_pricing TO metis_worker_runtime;
        GRANT SELECT (id, org_id, default_team, revoked_at, expires_at, first_used_at, last_used_at,
            request_count, error_count, events_ingested, bytes_ingested, total_latency_ms,
            logs_requests, metrics_requests, traces_requests, last_status_code, last_signal)
            ON ingest_keys TO metis_worker_runtime;
        GRANT UPDATE (first_used_at, last_used_at, request_count, error_count, events_ingested,
            bytes_ingested, total_latency_ms, logs_requests, metrics_requests, traces_requests,
            last_status_code, last_signal) ON ingest_keys TO metis_worker_runtime;
        GRANT SELECT, INSERT, UPDATE ON ingest_key_daily_stats, daily_user_stats,
            platform_pipeline_hourly TO metis_worker_runtime;
        GRANT SELECT, INSERT ON ingest_event_identities, ingest_stream_offsets
            TO metis_worker_runtime;
        GRANT SELECT (org_id, user_identifier, account_uuid, team_name, first_seen_at, last_seen_at),
            INSERT (org_id, user_identifier, account_uuid, team_name, is_licensed, first_seen_at, last_seen_at),
            UPDATE (account_uuid, team_name, first_seen_at, last_seen_at)
            ON seats TO metis_worker_runtime;
        GRANT INSERT ON api_events, tool_events, activity_metrics, audit_logs,
            platform_dlq_events, platform_instance_snapshots TO metis_worker_runtime;
        GRANT USAGE ON SEQUENCE platform_dlq_events_id_seq, platform_instance_snapshots_id_seq
            TO metis_worker_runtime;
        """
    )


def downgrade() -> None:
    # Roles can also be used by another Metis database in the cluster.
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I
                FROM metis_edge_runtime, metis_worker_runtime', current_schema());
            EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA %I
                FROM metis_edge_runtime, metis_worker_runtime', current_schema());
            EXECUTE format('REVOKE ALL ON SCHEMA %I
                FROM metis_edge_runtime, metis_worker_runtime', current_schema());
        END $$;
        """
    )
