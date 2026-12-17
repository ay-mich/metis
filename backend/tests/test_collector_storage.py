from __future__ import annotations

import gzip
import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from metis.collector.sanitizer import SanitizedBatch
from metis.collector.storage import EncryptedDiskQueue


def _make_batch(
    signal: str = "logs",
    event_count: int = 3,
    payload: bytes = b"secret-otlp-protobuf-payload-data",
    oldest_ts: float = 1000.0,
) -> SanitizedBatch:
    return SanitizedBatch(
        signal=signal,  # type: ignore[arg-type]
        payload_gzip=gzip.compress(payload, compresslevel=1),
        event_count=event_count,
        dropped_records=0,
        oldest_event_ts=oldest_ts,
        content_type="application/x-protobuf",
    )


def test_encrypted_queue_encrypts_at_rest_and_round_trips(tmp_path: Path) -> None:
    key = os.urandom(32)
    queue = EncryptedDiskQueue(
        tmp_path, key, max_buffer_bytes=1_000_000, max_retention_days=7
    )
    try:
        marker = b"UNIQUE_PLAINTEXT_MARKER_987654321"
        batch = _make_batch(payload=marker, event_count=4, oldest_ts=1234.5)
        accepted, dropped = queue.enqueue(
            batch, priority=1, extra_headers={"X-Test": "1"}, now=2000.0
        )
        assert (accepted, dropped) == (True, 0)

        # Ensure raw plaintext marker is NOT present anywhere in queue.db / WAL.
        for fname in ("queue.db", "queue.db-wal"):
            fpath = tmp_path / fname
            if fpath.exists():
                assert marker not in fpath.read_bytes()

        if os.name == "posix":
            assert stat.S_IMODE((tmp_path / "queue.db").stat().st_mode) == 0o600

        leased = queue.lease_next(now=2001.0, lease_sec=10.0)
        assert leased is not None
        assert leased.signal == "logs"
        assert leased.event_count == 4
        assert leased.attempts == 1
        assert leased.extra_headers == {"X-Test": "1"}
        assert gzip.decompress(leased.payload_gzip) == marker

        # While leased, lease_next returns None.
        assert queue.lease_next(now=2005.0, lease_sec=10.0) is None

        # After lease expiry, item is leaseable again; nack reschedules it.
        re_leased = queue.lease_next(now=2012.0, lease_sec=10.0)
        assert re_leased is not None and re_leased.attempts == 2
        queue.nack(re_leased.id, next_attempt_at=2020.0)
        assert queue.lease_next(now=2015.0) is None

        ready = queue.lease_next(now=2021.0)
        assert ready is not None
        queue.ack(ready.id, ready.event_count, now=2022.0)

        st = queue.stats(now=2022.0)
        assert st.queued_batches == 0
        assert st.queued_events == 0
        assert st.total_enqueued_events == 4
        assert st.total_delivered_events == 4
        assert st.last_delivery_at == 2022.0
    finally:
        queue.close()


def test_queue_priority_live_ahead_of_replay(tmp_path: Path) -> None:
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    try:
        queue.enqueue(
            _make_batch(payload=b"replay-1", event_count=1), priority=1, now=100.0
        )
        queue.enqueue(
            _make_batch(payload=b"replay-2", event_count=1), priority=1, now=101.0
        )
        queue.enqueue(
            _make_batch(payload=b"live-1", event_count=1), priority=0, now=102.0
        )

        first = queue.lease_next(now=103.0)
        second = queue.lease_next(now=103.0)
        third = queue.lease_next(now=103.0)
        assert first is not None and gzip.decompress(first.payload_gzip) == b"live-1"
        assert (
            second is not None and gzip.decompress(second.payload_gzip) == b"replay-1"
        )
        assert third is not None and gzip.decompress(third.payload_gzip) == b"replay-2"
    finally:
        queue.close()


def test_queue_ttl_purge_and_size_eviction_policies(tmp_path: Path) -> None:
    # 1. TTL eviction
    q_ttl = EncryptedDiskQueue(tmp_path / "ttl", os.urandom(32), max_retention_days=1)
    try:
        q_ttl.enqueue(_make_batch(event_count=5), now=1000.0)
        q_ttl.enqueue(_make_batch(event_count=2), now=1000.0 + 86400.0 - 10.0)
        purged = q_ttl.purge_expired(now=1000.0 + 86400.0 + 1.0)
        assert purged == 1
        st = q_ttl.stats(now=1000.0 + 86400.0 + 1.0)
        assert st.queued_batches == 1
        assert st.queued_events == 2
        assert st.evictions_ttl == 1
        assert st.total_dropped_events == 5
    finally:
        q_ttl.close()

    # 2. Size eviction: drop_oldest (min max_buffer_bytes is 65536)
    big_payload = os.urandom(28_000)  # incompressible random bytes -> ~28KB gzipped
    q_drop = EncryptedDiskQueue(
        tmp_path / "drop",
        os.urandom(32),
        max_buffer_bytes=65536,
        eviction_policy="drop_oldest",
    )
    try:
        assert q_drop.enqueue(
            _make_batch(payload=big_payload, event_count=10), priority=1, now=10.0
        ) == (True, 0)
        assert q_drop.enqueue(
            _make_batch(payload=big_payload, event_count=10), priority=1, now=11.0
        ) == (True, 0)
        accepted, dropped = q_drop.enqueue(
            _make_batch(payload=big_payload, event_count=7), priority=0, now=12.0
        )
        assert accepted is True
        assert dropped == 10
        st = q_drop.stats(now=12.0)
        assert st.queued_batches == 2
        assert st.evictions_size == 1
        assert st.total_dropped_events == 10

        # Oversized single batch (> max_buffer_bytes) is rejected cleanly.
        huge = os.urandom(70_000)
        assert q_drop.enqueue(_make_batch(payload=huge, event_count=3), now=13.0) == (
            False,
            3,
        )
    finally:
        q_drop.close()

    # 3. Size eviction: reject_new
    q_rej = EncryptedDiskQueue(
        tmp_path / "rej",
        os.urandom(32),
        max_buffer_bytes=65536,
        eviction_policy="reject_new",
    )
    try:
        assert q_rej.enqueue(
            _make_batch(payload=big_payload, event_count=5), now=10.0
        ) == (True, 0)
        assert q_rej.enqueue(
            _make_batch(payload=big_payload, event_count=5), now=11.0
        ) == (True, 0)
        assert q_rej.enqueue(
            _make_batch(payload=big_payload, event_count=9), now=12.0
        ) == (False, 9)
        st = q_rej.stats(now=12.0)
        assert st.queued_batches == 2
        assert st.total_dropped_events == 9
    finally:
        q_rej.close()


def test_queue_drops_tampered_ciphertext_and_continues(tmp_path: Path) -> None:
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    try:
        queue.enqueue(
            _make_batch(payload=b"corrupt-me", event_count=6), priority=0, now=100.0
        )
        queue.enqueue(
            _make_batch(payload=b"still-valid", event_count=2), priority=1, now=101.0
        )

        # Tamper with row 1's ciphertext directly in SQLite.
        conn = sqlite3.connect(tmp_path / "queue.db")
        row = conn.execute(
            "SELECT id, ciphertext FROM queue_items ORDER BY id ASC LIMIT 1"
        ).fetchone()
        tampered = bytes([row[1][0] ^ 0xFF]) + row[1][1:]
        conn.execute(
            "UPDATE queue_items SET ciphertext = ? WHERE id = ?", (tampered, row[0])
        )
        conn.commit()
        conn.close()

        leased = queue.lease_next(now=102.0)
        assert leased is not None
        assert gzip.decompress(leased.payload_gzip) == b"still-valid"
        st = queue.stats(now=102.0)
        assert st.total_dropped_events == 6
    finally:
        queue.close()


def test_queue_thread_safety(tmp_path: Path) -> None:
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    try:

        def worker(idx: int) -> None:
            for j in range(5):
                queue.enqueue(
                    _make_batch(payload=f"w-{idx}-{j}".encode(), event_count=1),
                    now=1000.0 + j,
                )
                item = queue.lease_next(now=1005.0 + j)
                if item is not None:
                    queue.ack(item.id, item.event_count, now=1006.0 + j)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(worker, range(4)))

        while (item := queue.lease_next(now=2000.0)) is not None:
            queue.ack(item.id, item.event_count, now=2001.0)

        st = queue.stats(now=2002.0)
        assert st.queued_batches == 0
        assert st.total_enqueued_events == 20
        assert st.total_delivered_events == 20
    finally:
        queue.close()


def test_legacy_queue_and_wrong_destination_fail_closed(tmp_path: Path) -> None:
    key = os.urandom(32)
    queue = EncryptedDiskQueue(tmp_path, key)
    queue.enqueue(_make_batch(), now=10)
    with pytest.raises(ValueError, match="unverified queue"):
        queue.bind_destination("https://other.invalid", "synthetic")
    assert queue.stats(now=10).queued_batches == 1
    queue.close()


def test_eviction_over_multiple_chunks(tmp_path: Path) -> None:
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32), max_buffer_bytes=65536)
    for _ in range(150):
        assert queue.enqueue(_make_batch(event_count=1), now=100)[0]
    ok, evicted = queue.enqueue(
        _make_batch(payload=os.urandom(64000), event_count=1), now=100
    )
    assert ok and evicted > 64
    stats = queue.stats(now=100)
    assert stats.queued_batches == stats.queued_events == 151 - evicted
    assert stats.total_dropped_events == evicted
    assert stats.queued_bytes <= stats.max_buffer_bytes
    queue.close()
