"""Track applied Kafka/Redpanda stream offsets transactionally for safe replay."""

from alembic import op

revision = "0009_stream_replay_tracking"
down_revision = "0008_telemetry_integrity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ingest_stream_offsets (
            stream_id       TEXT NOT NULL,
            topic           TEXT NOT NULL,
            partition_id    INTEGER NOT NULL CHECK (partition_id >= 0),
            record_offset   BIGINT NOT NULL CHECK (record_offset >= 0),
            applied_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (stream_id, topic, partition_id, record_offset)
        );

        CREATE INDEX idx_ingest_stream_offsets_applied_at
            ON ingest_stream_offsets (applied_at);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ingest_stream_offsets;")
