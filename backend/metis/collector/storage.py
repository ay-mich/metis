"""AES-256-GCM encrypted SQLite WAL disk buffer for the local Metis collector."""

from __future__ import annotations

import hmac
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from metis.collector.config import chmod_private, ensure_private_dir
from metis.collector.sanitizer import SanitizedBatch

logger = logging.getLogger("metis.collector.storage")

QUEUE_DB_FILENAME = "queue.db"


@dataclass(frozen=True, slots=True)
class QueuedBatch:
    """Decrypted queued OTLP batch leased for delivery."""

    id: int
    signal: Literal["logs", "metrics", "traces"]
    payload_gzip: bytes
    content_type: str
    event_count: int
    enqueued_at: float
    oldest_event_ts: float
    attempts: int
    priority: int
    extra_headers: dict[str, str]


@dataclass(frozen=True, slots=True)
class QueueStats:
    """Point-in-time metrics and lifetime counters for the encrypted disk queue."""

    queued_batches: int
    queued_events: int
    queued_bytes: int
    max_buffer_bytes: int
    buffer_utilization_pct: float
    oldest_queued_at: float | None
    oldest_event_ts: float | None
    total_enqueued_events: int
    total_delivered_events: int
    total_dropped_events: int
    evictions_size: int
    evictions_ttl: int
    auth_errors: int
    outage_started_at: float | None
    last_delivery_at: float | None


_META_INT_KEYS = (
    "total_enqueued_events",
    "total_delivered_events",
    "total_dropped_events",
    "evictions_size",
    "evictions_ttl",
    "auth_errors",
)


class EncryptedDiskQueue:
    """Thread-safe SQLite WAL queue storing AES-256-GCM encrypted OTLP batches."""

    def __init__(
        self,
        data_dir: Path | str,
        queue_key: bytes,
        *,
        max_buffer_bytes: int = 512 * 1024 * 1024,
        max_retention_days: int = 7,
        eviction_policy: Literal["drop_oldest", "reject_new"] = "drop_oldest",
    ) -> None:
        if len(queue_key) != 32:
            raise ValueError("queue_key must be exactly 32 bytes for AES-256-GCM")
        self._data_dir = ensure_private_dir(Path(data_dir).expanduser())
        self._db_path = self._data_dir / QUEUE_DB_FILENAME
        self._aesgcm = AESGCM(queue_key)
        self._binding_key = hmac.digest(queue_key, b"collector-destination", "sha256")
        self._max_buffer_bytes = max(65536, int(max_buffer_bytes))
        self._max_retention_sec = max(1, int(max_retention_days)) * 86400.0
        self._eviction_policy = eviction_policy
        self._lock = threading.Lock()
        self._closed = False

        self._conn = sqlite3.connect(
            self._db_path,
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._enforce_db_permissions()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA auto_vacuum=INCREMENTAL;")
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=FULL;")
            cur.execute("PRAGMA temp_store=MEMORY;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS queue_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 1,
                    enqueued_ns INTEGER NOT NULL,
                    enqueued_at REAL NOT NULL,
                    oldest_event_ts REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    next_attempt_at REAL NOT NULL,
                    leased_until REAL NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    event_count INTEGER NOT NULL,
                    cipher_bytes INTEGER NOT NULL,
                    nonce BLOB NOT NULL,
                    ciphertext BLOB NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_queue_dequeue
                ON queue_items (priority ASC, next_attempt_at ASC, id ASC);
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS collector_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # One-time migration for existing buffers. Triggers account for every
            # removal path, including expiry, corruption, delivery and eviction.
            cur.executescript("""
                BEGIN IMMEDIATE;
                CREATE INDEX IF NOT EXISTS queue_expiry ON queue_items(expires_at);
                CREATE INDEX IF NOT EXISTS queue_oldest ON queue_items(oldest_event_ts);
                CREATE INDEX IF NOT EXISTS queue_enqueued ON queue_items(enqueued_at);
                CREATE INDEX IF NOT EXISTS queue_eviction ON queue_items(priority DESC, id);
                CREATE TABLE IF NOT EXISTS queue_totals (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    batches INTEGER, events INTEGER, bytes INTEGER
                );
                INSERT OR IGNORE INTO queue_totals
                    SELECT 1, (SELECT COUNT(*) FROM queue_items),
                           (SELECT COALESCE(SUM(event_count),0) FROM queue_items),
                           (SELECT COALESCE(SUM(cipher_bytes),0) FROM queue_items)
                    WHERE NOT EXISTS (SELECT 1 FROM queue_totals);
                CREATE TRIGGER IF NOT EXISTS queue_added AFTER INSERT ON queue_items BEGIN
                    UPDATE queue_totals SET batches=batches+1, events=events+NEW.event_count,
                        bytes=bytes+NEW.cipher_bytes;
                END;
                CREATE TRIGGER IF NOT EXISTS queue_removed AFTER DELETE ON queue_items BEGIN
                    UPDATE queue_totals SET batches=batches-1, events=events-OLD.event_count,
                        bytes=bytes-OLD.cipher_bytes;
                END;
                COMMIT;
            """)
            for key in _META_INT_KEYS:
                cur.execute(
                    "INSERT OR IGNORE INTO collector_meta (key, value) VALUES (?, '0');",
                    (key,),
                )

    def bind_destination(
        self, url: str, key: str, *, previous_key: str | None = None
    ) -> None:
        """Quarantine unbound or mismatched backlogs. Rotation requires verified workspace equality."""

        def fingerprint(token: str) -> str:
            return hmac.digest(
                self._binding_key, json.dumps([url, token]).encode(), "sha256"
            ).hex()

        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            row = cur.execute(
                "SELECT value FROM collector_meta WHERE key='destination'"
            ).fetchone()
            expected = fingerprint(previous_key or key)
            if (row is None or not hmac.compare_digest(row[0], expected)) and (
                row or cur.execute("SELECT 1 FROM queue_items LIMIT 1").fetchone()
            ):
                raise ValueError(
                    "Collector destination mismatch or unverified queue. "
                    "Restore the original credentials or use a separate data directory."
                )
            self._set_meta_value(cur, "destination", fingerprint(key))

    def workspace(self, verified: str | None = None) -> str | None:
        """Remember the workspace confirmed by an authenticated server response."""
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            row = cur.execute(
                "SELECT value FROM collector_meta WHERE key='workspace'"
            ).fetchone()
            if verified:
                if row and row[0] != verified:
                    raise ValueError("Collector workspace mismatch")
                self._set_meta_value(cur, "workspace", verified)
            return row[0] if row else verified

    def restore_backlog(self, now: float) -> bool:
        with self._lock, self._conn:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            self._purge_expired_locked(cur, now)
            cur.execute("UPDATE queue_items SET priority=1 WHERE priority=0")
            return bool(cur.execute("SELECT batches FROM queue_totals").fetchone()[0])

    def _enforce_db_permissions(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            chmod_private(self._data_dir / f"{QUEUE_DB_FILENAME}{suffix}", 0o600)

    def _get_meta_int(self, cur: sqlite3.Cursor, key: str) -> int:
        row = cur.execute(
            "SELECT value FROM collector_meta WHERE key = ?", (key,)
        ).fetchone()
        return int(row["value"]) if row is not None else 0

    def _add_meta_int(self, cur: sqlite3.Cursor, key: str, delta: int) -> None:
        if delta == 0:
            return
        cur.execute(
            """
            INSERT INTO collector_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + ? AS TEXT);
            """,
            (key, str(delta), delta),
        )

    def _get_meta_float(self, cur: sqlite3.Cursor, key: str) -> float | None:
        row = cur.execute(
            "SELECT value FROM collector_meta WHERE key = ?", (key,)
        ).fetchone()
        if row is None or row["value"] == "":
            return None
        return float(row["value"])

    def _set_meta_value(self, cur: sqlite3.Cursor, key: str, value: str | None) -> None:
        if value is None:
            cur.execute("DELETE FROM collector_meta WHERE key = ?", (key,))
        else:
            cur.execute(
                """
                INSERT INTO collector_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                """,
                (key, value),
            )

    @staticmethod
    def _aad(signal: str, enqueued_ns: int) -> bytes:
        return f"{signal}:{enqueued_ns}".encode()

    def _encrypt_batch(
        self,
        batch: SanitizedBatch,
        enqueued_ns: int,
        extra_headers: dict[str, str] | None,
    ) -> tuple[bytes, bytes]:
        header = json.dumps(
            {
                "content_type": batch.content_type,
                "extra_headers": extra_headers or {},
            },
            separators=(",", ":"),
        ).encode("utf-8")
        plaintext = len(header).to_bytes(4, "big") + header + batch.payload_gzip
        nonce = os.urandom(12)
        ciphertext = self._aesgcm.encrypt(
            nonce, plaintext, self._aad(batch.signal, enqueued_ns)
        )
        return nonce, ciphertext

    def _decrypt_row(self, row: sqlite3.Row) -> QueuedBatch:
        signal = str(row["signal"])
        enqueued_ns = int(row["enqueued_ns"])
        plaintext = self._aesgcm.decrypt(
            bytes(row["nonce"]),
            bytes(row["ciphertext"]),
            self._aad(signal, enqueued_ns),
        )
        if len(plaintext) < 4:
            raise ValueError("Corrupt decrypted queue payload")
        header_len = int.from_bytes(plaintext[:4], "big")
        if header_len < 2 or 4 + header_len > len(plaintext):
            raise ValueError("Corrupt decrypted queue header")
        meta = json.loads(plaintext[4 : 4 + header_len].decode("utf-8"))
        payload_gzip = plaintext[4 + header_len :]
        return QueuedBatch(
            id=int(row["id"]),
            signal=signal,  # type: ignore[arg-type]
            payload_gzip=payload_gzip,
            content_type=str(meta.get("content_type") or "application/x-protobuf"),
            event_count=int(row["event_count"]),
            enqueued_at=float(row["enqueued_at"]),
            oldest_event_ts=float(row["oldest_event_ts"]),
            attempts=int(row["attempts"]),
            priority=int(row["priority"]),
            extra_headers={
                str(k): str(v) for k, v in dict(meta.get("extra_headers") or {}).items()
            },
        )

    def _purge_expired_locked(self, cur: sqlite3.Cursor, now_ts: float) -> int:
        events = cur.execute(
            "SELECT SUM(event_count) FROM queue_items WHERE expires_at <= ?", (now_ts,)
        ).fetchone()[0]
        if events is None:
            return 0
        cur.execute("DELETE FROM queue_items WHERE expires_at <= ?", (now_ts,))
        count = cur.rowcount
        self._add_meta_int(cur, "total_dropped_events", events)
        self._add_meta_int(cur, "evictions_ttl", count)
        return count

    def purge_expired(self, now: float | None = None) -> int:
        """Delete expired rows beyond max_retention_days and return evicted batch count."""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                count = self._purge_expired_locked(cur, now_ts)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise
            if count > 0:
                cur.execute("PRAGMA incremental_vacuum(64);")
            return count

    def enqueue(
        self,
        batch: SanitizedBatch,
        *,
        priority: int = 1,
        extra_headers: dict[str, str] | None = None,
        now: float | None = None,
    ) -> tuple[bool, int]:
        """Encrypt and persist *batch* to disk, enforcing TTL and max_buffer_bytes.

        Returns ``(accepted, dropped_events)`` where ``dropped_events`` counts events
        evicted under ``drop_oldest`` or rejected under ``reject_new``.
        """
        now_ts = time.time() if now is None else float(now)
        enqueued_ns = int(now_ts * 1_000_000_000)
        nonce, ciphertext = self._encrypt_batch(batch, enqueued_ns, extra_headers)
        cipher_len = len(ciphertext)
        expires_at = now_ts + self._max_retention_sec

        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                purged = self._purge_expired_locked(cur, now_ts)
                if cipher_len > self._max_buffer_bytes:
                    self._add_meta_int(cur, "total_dropped_events", batch.event_count)
                    cur.execute("COMMIT;")
                    return False, batch.event_count

                row = cur.execute(
                    "SELECT bytes AS total_bytes FROM queue_totals"
                ).fetchone()
                current_bytes = int(row["total_bytes"]) if row is not None else 0
                evicted_events = 0
                evicted_batches = 0

                if current_bytes + cipher_len > self._max_buffer_bytes:
                    if self._eviction_policy == "reject_new":
                        self._add_meta_int(
                            cur, "total_dropped_events", batch.event_count
                        )
                        cur.execute("COMMIT;")
                        return False, batch.event_count

                    while current_bytes + cipher_len > self._max_buffer_bytes:
                        candidates = cur.execute(
                            """SELECT id, event_count, cipher_bytes FROM queue_items
                               ORDER BY priority DESC, id ASC LIMIT 64"""
                        ).fetchall()
                        if not candidates:
                            break
                        to_delete = []
                        for cand in candidates:
                            if current_bytes + cipher_len <= self._max_buffer_bytes:
                                break
                            to_delete.append((int(cand["id"]),))
                            current_bytes -= int(cand["cipher_bytes"])
                            evicted_events += int(cand["event_count"])
                            evicted_batches += 1
                        cur.executemany(
                            "DELETE FROM queue_items WHERE id = ?", to_delete
                        )

                    if current_bytes + cipher_len > self._max_buffer_bytes:
                        self._add_meta_int(
                            cur, "total_dropped_events", batch.event_count
                        )
                        cur.execute("COMMIT;")
                        return False, batch.event_count

                    if evicted_batches:
                        self._add_meta_int(cur, "total_dropped_events", evicted_events)
                        self._add_meta_int(cur, "evictions_size", evicted_batches)

                cur.execute(
                    """
                    INSERT INTO queue_items (
                        signal, priority, enqueued_ns, enqueued_at, oldest_event_ts,
                        expires_at, next_attempt_at, leased_until, attempts,
                        event_count, cipher_bytes, nonce, ciphertext
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                    """,
                    (
                        batch.signal,
                        int(priority),
                        enqueued_ns,
                        now_ts,
                        float(batch.oldest_event_ts),
                        expires_at,
                        now_ts,
                        int(batch.event_count),
                        cipher_len,
                        sqlite3.Binary(nonce),
                        sqlite3.Binary(ciphertext),
                    ),
                )
                self._add_meta_int(cur, "total_enqueued_events", batch.event_count)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

            if purged > 0 or evicted_batches > 0:
                cur.execute("PRAGMA incremental_vacuum(64);")
            self._enforce_db_permissions()
            return True, evicted_events

    def lease_next(
        self,
        now: float | None = None,
        lease_sec: float = 30.0,
        *,
        live_only: bool = False,
    ) -> QueuedBatch | None:
        """Lease and decrypt the highest-priority eligible batch, dropping corrupt rows."""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.cursor()
            while True:
                cur.execute("BEGIN IMMEDIATE;")
                try:
                    self._purge_expired_locked(cur, now_ts)
                    row = cur.execute(
                        """
                        SELECT id, signal, priority, enqueued_ns, enqueued_at, oldest_event_ts,
                               attempts, event_count, nonce, ciphertext
                        FROM queue_items
                        WHERE next_attempt_at <= ? AND leased_until <= ? AND priority <= ?
                        ORDER BY priority ASC, next_attempt_at ASC, id ASC
                        LIMIT 1
                        """,
                        (now_ts, now_ts, 0 if live_only else 1),
                    ).fetchone()
                    if row is None:
                        cur.execute("COMMIT;")
                        return None

                    item_id = int(row["id"])
                    try:
                        batch = self._decrypt_row(row)
                    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
                        cur.execute("DELETE FROM queue_items WHERE id = ?", (item_id,))
                        self._add_meta_int(
                            cur, "total_dropped_events", int(row["event_count"])
                        )
                        cur.execute("COMMIT;")
                        logger.warning(
                            "Dropped corrupt encrypted queue row id=%s (%s)",
                            item_id,
                            type(exc).__name__,
                        )
                        continue

                    cur.execute(
                        """
                        UPDATE queue_items
                        SET leased_until = ?, attempts = attempts + 1
                        WHERE id = ?
                        """,
                        (now_ts + lease_sec, item_id),
                    )
                    cur.execute("COMMIT;")
                    return QueuedBatch(
                        id=batch.id,
                        signal=batch.signal,
                        payload_gzip=batch.payload_gzip,
                        content_type=batch.content_type,
                        event_count=batch.event_count,
                        enqueued_at=batch.enqueued_at,
                        oldest_event_ts=batch.oldest_event_ts,
                        attempts=batch.attempts + 1,
                        priority=batch.priority,
                        extra_headers=batch.extra_headers,
                    )
                except Exception:
                    cur.execute("ROLLBACK;")
                    raise

    def ack(self, item_id: int, event_count: int, now: float | None = None) -> None:
        """Delete a delivered batch and record delivery counters."""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                res = cur.execute("DELETE FROM queue_items WHERE id = ?", (item_id,))
                if res.rowcount > 0:
                    self._add_meta_int(cur, "total_delivered_events", event_count)
                    self._set_meta_value(cur, "last_delivery_at", str(now_ts))
                cur.execute("COMMIT;")
                if res.rowcount > 0:
                    cur.execute("PRAGMA incremental_vacuum(32);")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def nack(self, item_id: int, *, next_attempt_at: float) -> None:
        """Release lease and schedule *item_id* for retry at *next_attempt_at*."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    UPDATE queue_items
                    SET leased_until = 0, priority = 1, next_attempt_at = ?
                    WHERE id = ?
                    """,
                    (float(next_attempt_at), item_id),
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def reset_backoff(self, now: float | None = None) -> None:
        """Make all queued batches immediately eligible for delivery."""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                cur.execute(
                    """
                    UPDATE queue_items
                    SET next_attempt_at = ?
                    WHERE next_attempt_at > ?
                    """,
                    (now_ts, now_ts),
                )
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def drop_invalid(self, item_id: int, event_count: int) -> None:
        """Remove a permanently rejected batch (400/413/415) and increment dropped count."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                res = cur.execute("DELETE FROM queue_items WHERE id = ?", (item_id,))
                if res.rowcount > 0:
                    self._add_meta_int(cur, "total_dropped_events", event_count)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def record_auth_error(self) -> None:
        """Increment persisted auth error counter."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                self._add_meta_int(cur, "auth_errors", 1)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def set_outage_started(self, ts: float) -> None:
        """Persist outage start timestamp if not already active."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                if self._get_meta_float(cur, "outage_started_at") is None:
                    self._set_meta_value(cur, "outage_started_at", str(float(ts)))
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def clear_outage_started(self) -> None:
        """Clear persisted outage start timestamp on recovery."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                self._set_meta_value(cur, "outage_started_at", None)
                cur.execute("COMMIT;")
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def stats(self, now: float | None = None) -> QueueStats:
        """Purge expired items and return current queue utilization and counters."""
        now_ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE;")
            try:
                self._purge_expired_locked(cur, now_ts)
                agg = cur.execute(
                    """
                    SELECT batches, events, bytes,
                           (SELECT MIN(enqueued_at) FROM queue_items) AS oldest_queued_at,
                           (SELECT MIN(oldest_event_ts) FROM queue_items) AS oldest_event_ts
                    FROM queue_totals
                    """
                ).fetchone()
                queued_bytes = int(agg["bytes"]) if agg is not None else 0
                util = (
                    round((queued_bytes / self._max_buffer_bytes) * 100.0, 2)
                    if self._max_buffer_bytes > 0
                    else 0.0
                )
                result = QueueStats(
                    queued_batches=int(agg["batches"]) if agg is not None else 0,
                    queued_events=int(agg["events"]) if agg is not None else 0,
                    queued_bytes=queued_bytes,
                    max_buffer_bytes=self._max_buffer_bytes,
                    buffer_utilization_pct=util,
                    oldest_queued_at=(
                        float(agg["oldest_queued_at"])
                        if agg is not None and agg["oldest_queued_at"] is not None
                        else None
                    ),
                    oldest_event_ts=(
                        float(agg["oldest_event_ts"])
                        if agg is not None and agg["oldest_event_ts"] is not None
                        else None
                    ),
                    total_enqueued_events=self._get_meta_int(
                        cur, "total_enqueued_events"
                    ),
                    total_delivered_events=self._get_meta_int(
                        cur, "total_delivered_events"
                    ),
                    total_dropped_events=self._get_meta_int(
                        cur, "total_dropped_events"
                    ),
                    evictions_size=self._get_meta_int(cur, "evictions_size"),
                    evictions_ttl=self._get_meta_int(cur, "evictions_ttl"),
                    auth_errors=self._get_meta_int(cur, "auth_errors"),
                    outage_started_at=self._get_meta_float(cur, "outage_started_at"),
                    last_delivery_at=self._get_meta_float(cur, "last_delivery_at"),
                )
                cur.execute("COMMIT;")
                return result
            except Exception:
                cur.execute("ROLLBACK;")
                raise

    def db_size_bytes(self) -> int:
        """Return total on-disk byte size of queue.db plus WAL/SHM files."""
        total = 0
        for suffix in ("", "-wal", "-shm"):
            path = self._data_dir / f"{QUEUE_DB_FILENAME}{suffix}"
            if path.exists():
                total += path.stat().st_size
        return total

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True
