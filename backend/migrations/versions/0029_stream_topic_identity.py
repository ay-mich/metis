"""Bind replay checkpoints to their broker topic identities."""

from alembic import op

revision = "0029_stream_topic_identity"
down_revision = "0028_capture_hygiene_flag"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ingest_stream_topics (
            stream_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            cluster_id TEXT NOT NULL,
            topic_id UUID NOT NULL,
            PRIMARY KEY (stream_id, topic)
        );
        GRANT SELECT, INSERT ON ingest_stream_topics TO metis_worker_runtime;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE ingest_stream_topics")
