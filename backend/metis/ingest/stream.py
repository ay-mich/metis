from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import ssl
import time
import zlib
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, ConsumerRebalanceListener
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import (
    CommitFailedError,
    GroupCoordinatorNotAvailableError,
    IllegalGenerationError,
    IllegalStateError,
    IncompatibleBrokerVersion,
    KafkaError,
    NoError,
    NotCoordinatorForGroupError,
    RebalanceInProgressError,
    RequestTimedOutError,
    TopicAlreadyExistsError,
    UnknownMemberIdError,
    for_code,
)
from aiokafka.protocol.commit import OffsetCommitRequest
from aiokafka.structs import TopicPartition

from metis.config import settings
from metis.ingest.allowlist import SAFE_ERROR_TYPES, safe_metadata_text
from metis.ingest.genai_metrics import (
    EXPORTER_SOURCE_NAMES,
    METRIC_TYPES,
    valid_buckets,
)
from metis.ingest.kafka_metadata import TopicIdentity, TopicIdentityRequest
from metis.ingest.otlp import METRIC_NAME_MAP, event_time_window
from metis.ingest.providers import PROVIDER_SPECS
from metis.models import (
    ActivityMetric,
    ApiEvent,
    ContentCapture,
    GenAiMetricPoint,
    IngestItem,
    SeatPing,
    StreamSource,
    ToolEvent,
)
from metis.pipeline_monitor import emit_cloudwatch_metrics

logger = logging.getLogger("metis.ingest.stream")

_MAX_INT32 = 2_147_483_647
_MAX_COST_USD_EXCLUSIVE = Decimal("999999.9999995")
_MAX_METRIC_VALUE = 1_000_000_000.0
_MAX_STREAM_RECORD_BYTES = 16_384
_BATCH_MAGIC = b"MTB2"
_MAX_STREAM_BATCH_BYTES = 512_000
_MAX_STREAM_BATCH_DECOMPRESSED_BYTES = 2 * 1024 * 1024
_SIGNATURE_HEADER = "x-metis-event-signature"
_SURFACES = ("cli", "desktop", "ide", "api")
_METRIC_NAMES = frozenset(METRIC_NAME_MAP.values()) | {"loc_added", "loc_removed"}

_RECORD_SPECIFIC_DB_ERRORS = (
    asyncpg.ForeignKeyViolationError,
    asyncpg.CheckViolationError,
    asyncpg.NotNullViolationError,
    asyncpg.StringDataRightTruncationError,
    asyncpg.InvalidTextRepresentationError,
    asyncpg.NumericValueOutOfRangeError,
    asyncpg.CharacterNotInRepertoireError,
)


class StreamRecordTooLargeError(ValueError):
    """Raised when a single normalized stream record exceeds _MAX_STREAM_BATCH_BYTES."""


def _is_record_specific_db_error(exc: Exception) -> bool:
    # asyncpg.DataError also wraps client-side bind and codec bugs (without a server SQLSTATE).
    return isinstance(exc, _RECORD_SPECIFIC_DB_ERRORS)


class _RebalanceTracker(ConsumerRebalanceListener):
    """Tracks partition ownership and assignment generation across rebalances."""

    def __init__(self, on_revoked: Callable[[set[Any]], None] | None = None) -> None:
        self.assigned: set[Any] = set()
        self.revoked: set[Any] = set()
        self.generation: int = 0
        self.partition_generation: dict[Any, int] = {}
        self._on_revoked = on_revoked

    async def on_partitions_revoked(self, revoked: set[Any]) -> None:
        self.generation += 1
        self.revoked.update(revoked)
        self.assigned.difference_update(revoked)
        for tp in revoked:
            self.partition_generation.pop(tp, None)
        if self._on_revoked is not None:
            self._on_revoked(revoked)
        logger.info(
            "Redpanda partitions revoked (gen=%d): %s",
            self.generation,
            sorted(str(tp) for tp in revoked),
        )

    async def on_partitions_assigned(self, assigned: set[Any]) -> None:
        self.generation += 1
        self.assigned = set(assigned)
        self.revoked.difference_update(assigned)
        for tp in assigned:
            self.partition_generation[tp] = self.generation
        logger.info(
            "Redpanda partitions assigned (gen=%d): %s",
            self.generation,
            sorted(str(tp) for tp in assigned),
        )


@dataclass(slots=True)
class _DecodedRecord:
    record: Any
    items: list[IngestItem]
    source: StreamSource


def topic_for_item(item: IngestItem) -> str:
    """Route normalized telemetry items to their domain-specific Redpanda topic."""
    if isinstance(item, ContentCapture):
        return settings.kafka_content_topic
    if isinstance(item, (ActivityMetric, GenAiMetricPoint)):
        return settings.kafka_metrics_topic
    return settings.kafka_usage_topic


class StreamCheckpointAheadError(RuntimeError):
    """The broker's current topic may have reused offsets from a previous stream."""


def _cap_str(val: Any, max_len: int, *, identifier: bool = False) -> str:
    if not isinstance(val, str):
        raise TypeError("Invalid stream metadata")
    clean = safe_metadata_text(val, identifier=identifier)
    if clean is None:
        raise ValueError("Invalid stream metadata")
    return clean[:max_len]


def _opt_cap_str(val: Any, max_len: int, *, identifier: bool = False) -> str | None:
    return _cap_str(val, max_len, identifier=identifier) if val is not None else None


def _opt_content_str(val: Any, max_len: int = 16_384) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise TypeError("Invalid stream content capture text")
    return val[:max_len]


def _enum(val: Any, allowed: Collection[str]) -> str:
    if not isinstance(val, str) or val not in allowed:
        raise ValueError("Invalid stream event category")
    return val


def _optional_enum(value: Any, allowed: Collection[str]) -> str | None:
    return None if value is None else _enum(value, allowed)


def _optional_bool(value: Any) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise ValueError("Invalid stream event boolean")
    return value


def _bounded_int(
    val: Any,
    *,
    field: str,
    min_val: int = 0,
    max_val: int = _MAX_INT32,
) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise TypeError(f"Invalid integer for {field}")
    if val < min_val or val > max_val:
        raise ValueError(f"{field} out of range: {val}")
    return val


def _opt_bounded_int(
    val: Any,
    *,
    field: str,
    min_val: int,
    max_val: int,
) -> int | None:
    if val is None:
        return None
    return _bounded_int(val, field=field, min_val=min_val, max_val=max_val)


def _parse_cost_usd(raw_cost: Any) -> Decimal | None:
    if raw_cost is None:
        return None
    if isinstance(raw_cost, bool):
        raise TypeError("Invalid boolean for cost_usd")
    cost = Decimal(str(raw_cost))
    if not cost.is_finite() or cost < 0 or cost >= _MAX_COST_USD_EXCLUSIVE:
        raise ValueError(f"cost_usd out of range: {cost}")
    return cost


def _parse_metric_value(raw_val: Any) -> float:
    if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
        raise TypeError("Invalid numeric value for ActivityMetric.value")
    value = float(raw_val)
    if not math.isfinite(value) or value <= 0 or value > _MAX_METRIC_VALUE:
        raise ValueError(f"ActivityMetric.value out of range: {value}")
    return value


def _is_partition_owned(
    consumer: Any,
    tp: Any,
    tracker: _RebalanceTracker,
    *,
    expected_gen: int | None = None,
) -> bool:
    if expected_gen is not None and tracker.partition_generation.get(tp) != expected_gen:
        return False
    if tp in tracker.revoked:
        return False
    if hasattr(consumer, "assignment"):
        assignment = consumer.assignment()
        if assignment is not None and tp not in assignment:
            return False
    return True


def _safe_seek(
    consumer: Any,
    tp: Any,
    offset: int,
    tracker: _RebalanceTracker,
    *,
    expected_gen: int | None = None,
) -> bool:
    if not hasattr(consumer, "seek") or not _is_partition_owned(
        consumer, tp, tracker, expected_gen=expected_gen
    ):
        return False
    try:
        consumer.seek(tp, offset)
        return True
    except IllegalStateError:
        tracker.revoked.add(tp)
        tracker.partition_generation.pop(tp, None)
        logger.info("Skipped seek on revoked partition %s (offset=%d)", tp, offset)
        return False


def _record_age_seconds(rec: Any, now_epoch: float) -> float | None:
    ts_ms = getattr(rec, "timestamp", None)
    if isinstance(ts_ms, (int, float)) and ts_ms > 0:
        return max(0.0, now_epoch - (ts_ms / 1000.0))
    return None


def _kafka_security_kwargs() -> dict[str, Any]:
    """Build optional TLS / SASL kwargs for Redpanda Cloud, Confluent, or AWS MSK."""
    kwargs: dict[str, Any] = {}
    proto = (settings.kafka_security_protocol or "PLAINTEXT").upper()
    if proto != "PLAINTEXT":
        kwargs["security_protocol"] = proto
    if proto in ("SSL", "SASL_SSL"):
        kwargs["ssl_context"] = ssl.create_default_context()
    if proto in ("SASL_PLAINTEXT", "SASL_SSL") and settings.kafka_sasl_mechanism:
        kwargs["sasl_mechanism"] = settings.kafka_sasl_mechanism
        kwargs["sasl_plain_username"] = settings.kafka_sasl_username
        kwargs["sasl_plain_password"] = settings.kafka_sasl_password
    return kwargs


def _item_to_dict(item: IngestItem) -> dict[str, Any]:
    """Convert an already privacy-filtered IngestItem to a JSON-serializable dict."""
    event_id_hex = item.event_id.hex() if item.event_id else None
    if isinstance(item, ApiEvent):
        return {
            "kind": "api_event",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "session_id": item.session_id,
            "user_identifier": item.user_identifier,
            "account_uuid": item.account_uuid,
            "team_name": item.team_name,
            "agent_type": item.agent_type,
            "client_surface": item.client_surface,
            "client_version": item.client_version,
            "model": item.model,
            "event_type": item.event_type,
            "input_tokens": item.input_tokens,
            "output_tokens": item.output_tokens,
            "cache_read_tokens": item.cache_read_tokens,
            "cache_creation_tokens": item.cache_creation_tokens,
            "cost_usd": str(item.cost_usd) if item.cost_usd is not None else None,
            "duration_ms": item.duration_ms,
            "status_code": item.status_code,
            "error_type": item.error_type,
            "reasoning_tokens": item.reasoning_tokens,
            "event_id": event_id_hex,
        }
    if isinstance(item, ToolEvent):
        return {
            "kind": "tool_event",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "session_id": item.session_id,
            "user_identifier": item.user_identifier,
            "account_uuid": item.account_uuid,
            "team_name": item.team_name,
            "client_surface": item.client_surface,
            "tool_name": item.tool_name,
            "decision": item.decision,
            "success": item.success,
            "duration_ms": item.duration_ms,
            "agent_type": item.agent_type,
            "event_id": event_id_hex,
        }
    if isinstance(item, ActivityMetric):
        return {
            "kind": "activity_metric",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "session_id": item.session_id,
            "user_identifier": item.user_identifier,
            "account_uuid": item.account_uuid,
            "team_name": item.team_name,
            "client_surface": item.client_surface,
            "metric_name": item.metric_name,
            "value": item.value,
            "agent_type": item.agent_type,
            "event_id": event_id_hex,
        }
    if isinstance(item, GenAiMetricPoint):
        return {
            "kind": "genai_metric",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "started_at": item.started_at.astimezone(UTC).isoformat(),
            "series_id": item.series_id.hex(),
            "agent_type": item.agent_type,
            "team_name": item.team_name,
            "model": item.model,
            "metric_name": item.metric_name,
            "source_metric": item.source_metric,
            "cumulative": item.cumulative,
            "total": item.total,
            "bounds": item.bounds,
            "bucket_counts": item.bucket_counts,
            "event_id": event_id_hex,
        }
    if isinstance(item, SeatPing):
        return {
            "kind": "seat_ping",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "user_identifier": item.user_identifier,
            "account_uuid": item.account_uuid,
            "team_name": item.team_name,
            "event_id": event_id_hex,
        }
    if isinstance(item, ContentCapture):
        return {
            "kind": "content_capture",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "session_id": item.session_id,
            "user_identifier": item.user_identifier,
            "team_name": item.team_name,
            "agent_type": item.agent_type,
            "model": item.model,
            "capture_type": item.capture_type,
            "tool_name": item.tool_name,
            "prompt_text": item.prompt_text,
            "response_text": item.response_text,
            "tool_arguments": item.tool_arguments,
            "content_bytes": item.content_bytes,
            "event_id": event_id_hex,
            "capture_generation": item.capture_generation,
            "has_sensitive_pattern": item.has_sensitive_pattern,
        }
    raise TypeError(f"Unsupported IngestItem type: {type(item).__name__}")


def serialize_item(item: IngestItem) -> bytes:
    """Serialize an already privacy-filtered IngestItem to compact JSON bytes."""
    return json.dumps(_item_to_dict(item), separators=(",", ":")).encode("utf-8")


def _item_from_dict(data: dict[str, Any]) -> IngestItem:
    kind = data.get("kind")
    org_id = UUID(data["org_id"])
    occurred_at = datetime.fromisoformat(data["occurred_at"])
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=UTC)
    event_id_hex = data.get("event_id")
    if event_id_hex is None:
        event_id = None
    elif isinstance(event_id_hex, str):
        event_id = bytes.fromhex(event_id_hex)
        if len(event_id) != 32:
            raise ValueError(f"Invalid event_id length: {len(event_id)} (expected 32 bytes)")
    else:
        raise ValueError("Invalid event_id type")

    if kind == "api_event":
        return ApiEvent(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_cap_str(data["session_id"], 256, identifier=True),
            user_identifier=_cap_str(data["user_identifier"], 256, identifier=True),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256, identifier=True),
            team_name=_cap_str(data["team_name"], 120),
            agent_type=_enum(data["agent_type"], PROVIDER_SPECS),
            client_surface=_enum(data["client_surface"], _SURFACES),
            client_version=_opt_cap_str(data.get("client_version"), 64),
            model=_cap_str(data["model"], 128, identifier=True),
            event_type=_enum(data["event_type"], ("api_request", "api_error")),
            input_tokens=_bounded_int(data["input_tokens"], field="input_tokens"),
            output_tokens=_bounded_int(data["output_tokens"], field="output_tokens"),
            cache_read_tokens=_bounded_int(data["cache_read_tokens"], field="cache_read_tokens"),
            cache_creation_tokens=_bounded_int(
                data["cache_creation_tokens"], field="cache_creation_tokens"
            ),
            cost_usd=_parse_cost_usd(data.get("cost_usd")),
            duration_ms=_bounded_int(data["duration_ms"], field="duration_ms"),
            status_code=_opt_bounded_int(
                data.get("status_code"), field="status_code", min_val=100, max_val=599
            ),
            error_type=_optional_enum(data.get("error_type"), SAFE_ERROR_TYPES),
            reasoning_tokens=_bounded_int(
                data.get("reasoning_tokens", 0), field="reasoning_tokens"
            ),
            event_id=event_id,
        )
    if kind == "tool_event":
        return ToolEvent(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_cap_str(data["session_id"], 256, identifier=True),
            user_identifier=_cap_str(data["user_identifier"], 256, identifier=True),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256, identifier=True),
            team_name=_cap_str(data["team_name"], 120),
            client_surface=_enum(data["client_surface"], _SURFACES),
            tool_name=_cap_str(data["tool_name"], 128),
            decision=_optional_enum(data.get("decision"), ("accept", "reject")),
            success=_optional_bool(data.get("success")),
            duration_ms=_bounded_int(data["duration_ms"], field="duration_ms"),
            agent_type=_enum(data.get("agent_type", "claude_code"), PROVIDER_SPECS),
            event_id=event_id,
        )
    if kind == "activity_metric":
        return ActivityMetric(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_opt_cap_str(data.get("session_id"), 256, identifier=True),
            user_identifier=_cap_str(data["user_identifier"], 256, identifier=True),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256, identifier=True),
            team_name=_cap_str(data["team_name"], 120),
            client_surface=_enum(data["client_surface"], _SURFACES),
            metric_name=_enum(data["metric_name"], _METRIC_NAMES),
            value=_parse_metric_value(data["value"]),
            agent_type=_enum(data.get("agent_type", "claude_code"), PROVIDER_SPECS),
            event_id=event_id,
        )
    if kind == "genai_metric":
        bounds = tuple(data["bounds"])
        buckets = tuple(data["bucket_counts"])
        series_id = bytes.fromhex(data["series_id"])
        started_at = datetime.fromisoformat(data["started_at"])
        total = float(data["total"])
        cumulative = data["cumulative"]
        if (
            len(series_id) != 32 or not valid_buckets(bounds, buckets) or not 0 <= total <= 1e15
            or started_at.tzinfo is None or started_at > occurred_at or type(cumulative) is not bool
        ):
            raise ValueError("Invalid GenAI metric point")
        return GenAiMetricPoint(
            org_id, occurred_at, started_at, series_id,
            _enum(data["agent_type"], PROVIDER_SPECS), _cap_str(data["team_name"], 120),
            _cap_str(data["model"], 128, identifier=True),
            _enum(data["metric_name"], METRIC_TYPES),
            _enum(data["source_metric"], EXPORTER_SOURCE_NAMES),
            cumulative, total, bounds, buckets, event_id,
        )
    if kind == "seat_ping":
        return SeatPing(
            org_id=org_id,
            occurred_at=occurred_at,
            user_identifier=_cap_str(data["user_identifier"], 256, identifier=True),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256, identifier=True),
            team_name=_cap_str(data["team_name"], 120),
            event_id=event_id,
        )
    if kind == "content_capture":
        return ContentCapture(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_cap_str(data["session_id"], 256, identifier=True),
            user_identifier=_cap_str(data["user_identifier"], 256, identifier=True),
            team_name=_cap_str(data["team_name"], 120),
            agent_type=_enum(data.get("agent_type", "unknown"), (*PROVIDER_SPECS, "unknown")),
            model=_cap_str(data.get("model", "unknown"), 128, identifier=True),
            capture_type=_enum(data["capture_type"], ("prompt", "response", "tool_call", "exchange")),
            tool_name=_opt_cap_str(data.get("tool_name"), 128),
            prompt_text=_opt_content_str(data.get("prompt_text"), 16_384),
            response_text=_opt_content_str(data.get("response_text"), 16_384),
            tool_arguments=_opt_content_str(data.get("tool_arguments"), 16_384),
            content_bytes=_bounded_int(data.get("content_bytes", 0), field="content_bytes"),
            event_id=event_id,
            capture_generation=_opt_bounded_int(
                data.get("capture_generation"), field="capture_generation", min_val=0, max_val=2**63 - 1
            ),
            has_sensitive_pattern=_optional_bool(data.get("has_sensitive_pattern")) or False,
        )
    raise ValueError("Unknown stream event kind")


def deserialize_item(raw: bytes) -> IngestItem:
    """Deserialize a v1 JSON envelope from Redpanda back into a typed IngestItem."""
    if not isinstance(raw, bytes) or len(raw) > _MAX_STREAM_RECORD_BYTES:
        raise ValueError("Invalid stream record size")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Stream payload must be a JSON object")
    return _item_from_dict(data)


def _batch_prefix(org_id: UUID) -> bytes:
    return f'{{"v":2,"kind":"batch","org_id":"{org_id}","items":['.encode("ascii")


def _encode_stream_item(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def normalize_stream_item(item: IngestItem) -> IngestItem:
    return _item_from_dict(_item_to_dict(item))


def prepare_stream_item(item: IngestItem) -> tuple[IngestItem, bytes]:
    """Apply the consumer's field rules and encode the item once at the edge."""
    data = _item_to_dict(item)
    normalized = _item_from_dict(data)
    encoded = _encode_stream_item(data)
    if len(_batch_prefix(item.org_id)) + len(encoded) + 2 > _MAX_STREAM_BATCH_BYTES:
        raise StreamRecordTooLargeError("Single ingest item exceeds maximum stream envelope size")
    return normalized, encoded


def serialize_batch(items: list[IngestItem], *, org_id: UUID) -> bytes:
    """Serialize a homogeneous-org list of IngestItems into a UTF-8 JSON v2 batch envelope."""
    if not items:
        raise ValueError("Cannot serialize empty stream batch")
    return _batch_prefix(org_id) + b",".join(_encode_stream_item(_item_to_dict(item)) for item in items) + b"]}"


def _decode_v2_batch_dict(data: dict[str, Any]) -> list[IngestItem]:
    if data.get("v") != 2 or data.get("kind") != "batch":
        raise ValueError("Invalid stream batch envelope")
    org_id = UUID(data["org_id"])
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not (0 < len(raw_items) <= settings.ingest_max_events_per_request):
        raise ValueError("Invalid stream batch item list")

    items: list[IngestItem] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            raise TypeError("Stream batch item must be a JSON object")
        item = _item_from_dict(entry)
        if item.org_id != org_id:
            raise ValueError("Batch item org_id mismatch")
        items.append(item)
    return items


def deserialize_batch(raw: bytes) -> list[IngestItem]:
    """Deserialize a v2 JSON batch envelope, legacy MTB2 zlib batch, or v1 single-item record."""
    if not isinstance(raw, bytes):
        raise TypeError("Stream payload must be bytes")
    if len(raw) > _MAX_STREAM_BATCH_BYTES:
        raise ValueError("Invalid stream batch size")

    if raw.startswith(_BATCH_MAGIC):
        decompressor = zlib.decompressobj()
        decompressed = decompressor.decompress(
            raw[len(_BATCH_MAGIC):], _MAX_STREAM_BATCH_DECOMPRESSED_BYTES + 1
        )
        if len(decompressed) > _MAX_STREAM_BATCH_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
            raise ValueError("Stream batch exceeds maximum decompressed size")
        if not decompressor.eof or decompressor.unused_data:
            raise ValueError("Incomplete or trailing data in stream batch")
        data = json.loads(decompressed.decode("utf-8"))
        if not isinstance(data, dict):
            raise TypeError("Stream payload must be a JSON object")
        return _decode_v2_batch_dict(data)

    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Stream payload must be a JSON object")
    if data.get("v") == 2 and data.get("kind") == "batch":
        return _decode_v2_batch_dict(data)
    if len(raw) > _MAX_STREAM_RECORD_BYTES:
        raise ValueError("Invalid stream record size")
    return [_item_from_dict(data)]


def _event_signature(secret: str, payload: bytes) -> bytes:
    return hmac.digest(secret.encode("utf-8"), payload, "sha256")


def _verify_record(record: Any) -> list[IngestItem]:
    payload = record.value
    if not isinstance(payload, bytes) or len(payload) > _MAX_STREAM_BATCH_BYTES:
        raise ValueError("Invalid stream record size")
    if settings.metis_stream_signing_secret:
        signatures = [
            value for header, value in getattr(record, "headers", ()) or ()
            if header == _SIGNATURE_HEADER
        ]
        secrets = (
            settings.metis_stream_signing_secret, settings.metis_stream_previous_signing_secret
        )
        if len(signatures) != 1 or not isinstance(signatures[0], bytes) or not any(
            hmac.compare_digest(signatures[0], _event_signature(secret, payload))
            for secret in secrets if secret
        ):
            raise ValueError("Invalid stream record authentication")
    items = deserialize_batch(payload)
    min_time, max_time = event_time_window(datetime.now(UTC))
    expected_key = None
    for item in items:
        if not min_time <= item.occurred_at <= max_time:
            raise ValueError("Invalid stream event timestamp")
        if settings.metis_stream_signing_secret:
            if expected_key is None:
                expected_key = str(item.org_id).encode("ascii")
            if getattr(record, "key", None) != expected_key:
                raise ValueError("Invalid stream tenant routing")
    return items


async def ensure_redpanda_topics() -> None:
    """Idempotently create the domain telemetry and DLQ topics on Redpanda/Kafka."""
    if not settings.kafka_auto_create_topics:
        return
    admin = AIOKafkaAdminClient(
        bootstrap_servers=settings.kafka_bootstrap_servers,
        client_id="metis-admin",
        **_kafka_security_kwargs(),
    )
    try:
        await admin.start()
        specs = [
            (settings.kafka_usage_topic, settings.kafka_usage_partitions, settings.kafka_usage_retention_days),
            (settings.kafka_metrics_topic, settings.kafka_metrics_partitions, settings.kafka_metrics_retention_days),
            (settings.kafka_content_topic, settings.kafka_content_partitions, settings.kafka_content_retention_days),
            (settings.kafka_dlq_topic, settings.kafka_dlq_partitions, settings.kafka_dlq_retention_days),
        ]
        seen_names: set[str] = set()
        created_names: list[str] = []
        for name, partitions, retention_days in specs:
            if name in seen_names:
                continue
            seen_names.add(name)
            topic = NewTopic(
                name=name,
                num_partitions=partitions,
                replication_factor=settings.kafka_replication_factor,
                topic_configs={"retention.ms": str(retention_days * 86_400_000)},
            )
            try:
                await admin.create_topics(new_topics=[topic], validate_only=False)
                created_names.append(name)
            except TopicAlreadyExistsError:
                pass
        if created_names:
            logger.info("Created Redpanda topics: %s", ", ".join(created_names))
    except Exception as exc:  # noqa: BLE001
        # Topics may already be pre-provisioned by Terraform or restricted by ACLs
        logger.debug("Skipping automatic topic creation (%s)", type(exc).__name__)
    finally:
        try:
            await admin.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Ignoring Redpanda admin close error (%s)", type(exc).__name__)


class RedpandaProducer:
    """Durable Kafka-protocol producer that publishes sanitized OTLP items to Redpanda."""

    def __init__(self, *, on_dlq: Callable[..., None] | None = None) -> None:
        self._producer: AIOKafkaProducer | None = None
        self._inflight = asyncio.Semaphore(max(1, settings.stream_max_inflight_publishes))
        self._on_dlq = on_dlq
        self.connected: bool = False
        self.messages_published: int = 0
        self.batches_published: int = 0
        self.dlq_published: int = 0
        self.publish_timeouts: int = 0

    async def start(self) -> None:
        await ensure_redpanda_topics()
        req_timeout_ms = max(1000, int(settings.stream_publish_timeout_sec * 1000))
        self._producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            acks="all",
            compression_type="gzip",
            enable_idempotence=True,
            linger_ms=5,
            request_timeout_ms=req_timeout_ms,
            client_id="metis-ingest-edge",
            **_kafka_security_kwargs(),
        )
        await self._producer.start()
        self.connected = True
        logger.info(
            "Redpanda producer connected to %s (topics=%s,%s, timeout_ms=%d)",
            settings.kafka_bootstrap_servers,
            settings.kafka_usage_topic,
            settings.kafka_metrics_topic,
            req_timeout_ms,
        )

    async def stop(self) -> None:
        if self._producer is not None:
            try:
                await asyncio.wait_for(
                    self._producer.flush(),
                    timeout=min(5.0, settings.worker_shutdown_timeout_sec),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Timed out or failed flushing producer on stop (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(
                    self._producer.stop(),
                    timeout=min(5.0, settings.worker_shutdown_timeout_sec),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Timed out or failed stopping producer (%s)", type(exc).__name__)
            finally:
                self._producer = None
                self.connected = False

    async def check_ready(self, timeout_sec: float = 1.5) -> bool:
        """Actively probe broker connectivity via metadata refresh without requiring ingest traffic."""
        if self._producer is None:
            self.connected = False
            return False
        client = getattr(self._producer, "client", None)
        if client is None or not hasattr(client, "force_metadata_update"):
            return self.connected
        topics = {
            settings.kafka_usage_topic, settings.kafka_metrics_topic, settings.kafka_content_topic,
            settings.kafka_dlq_topic,
        }
        try:
            async with asyncio.timeout(max(0.2, timeout_sec)):
                await client.set_topics(topics)
                updated = await client.force_metadata_update()
            self.connected = bool(updated) and all(
                (partitions := client.cluster.partitions_for_topic(topic))
                and client.cluster.available_partitions_for_topic(topic) == partitions
                for topic in topics
            )
            return self.connected
        except (TimeoutError, KafkaError, OSError):
            self.connected = False
            return False

    @staticmethod
    def _encode_batch_chunks(
        items: list[bytes], *, org_id: UUID
    ) -> Iterator[tuple[bytes, int]]:
        prefix = _batch_prefix(org_id)
        capacity = _MAX_STREAM_BATCH_BYTES - len(prefix) - 2
        max_items = max(1, min(settings.stream_batch_max_items, settings.ingest_max_events_per_request))
        chunk: list[bytes] = []
        size = 0
        for encoded in items:
            if chunk and (len(chunk) >= max_items or size + 1 + len(encoded) > capacity):
                yield prefix + b",".join(chunk) + b"]}", len(chunk)
                chunk = []
                size = 0
            size += len(encoded) + bool(chunk)
            chunk.append(encoded)
        if chunk:
            yield prefix + b",".join(chunk) + b"]}", len(chunk)

    async def publish_many(self, items: list[IngestItem], *, encoded_items: list[bytes] | None = None) -> bool:
        """Publish sanitized items as compressed batch envelopes grouped by domain topic and org_id."""
        if not items:
            return True
        if self._producer is None:
            return False

        timeout_sec = max(0.2, float(settings.stream_publish_timeout_sec))
        acquired = False
        try:
            async with asyncio.timeout(timeout_sec):
                await self._inflight.acquire()
                acquired = True
                secret = settings.metis_stream_signing_secret
                grouped: dict[tuple[str, UUID], list[bytes]] = defaultdict(list)
                if encoded_items is None:
                    encoded_items = [_encode_stream_item(_item_to_dict(item)) for item in items]
                for item, encoded in zip(items, encoded_items, strict=True):
                    grouped[(topic_for_item(item), item.org_id)].append(encoded)

                # Validate every group before enqueuing any broker records. This also
                # covers internal callers that supply items without going through OTLP.
                for (_, org_id), group_items in grouped.items():
                    capacity = _MAX_STREAM_BATCH_BYTES - len(_batch_prefix(org_id)) - 2
                    if any(len(encoded) > capacity for encoded in group_items):
                        raise StreamRecordTooLargeError("Single ingest item exceeds maximum stream envelope size")

                futures = []
                for (topic, org_id), group_items in grouped.items():
                    key = str(org_id).encode("utf-8")
                    for value, count in self._encode_batch_chunks(group_items, org_id=org_id):
                        headers = [
                            ("x-metis-encoding", b"json-v2"),
                            ("x-metis-batch-size", str(count).encode("ascii")),
                        ]
                        if secret:
                            headers.append((_SIGNATURE_HEADER, _event_signature(secret, value)))
                        fut = await self._producer.send(topic, value=value, key=key, headers=headers)
                        futures.append(fut)
                await asyncio.gather(*futures)
            self.connected = True
            self.messages_published += len(items)
            self.batches_published += len(futures)
            return True
        except TimeoutError:
            self.connected = False
            self.publish_timeouts += 1
            logger.error(
                "Timed out publishing %d items to Redpanda after %.2fs",
                len(items),
                timeout_sec,
            )
            return False
        except (KafkaError, OSError) as exc:
            self.connected = False
            logger.error(
                "Failed to publish %d items to Redpanda (%s)",
                len(items),
                type(exc).__name__,
            )
            return False
        finally:
            if acquired:
                self._inflight.release()

    async def publish_dlq(
        self,
        raw_value: bytes,
        *,
        error_type: str,
        source_topic: str,
        source_partition: int,
        source_offset: int,
        org_id: UUID | None = None,
        signal: str = "stream",
        stage: str = "consumer",
        payload_bytes: int | None = None,
    ) -> bool:
        """Route a quarantined record's metadata to the Dead-Letter Queue topic."""
        if self._producer is None:
            return False

        size = payload_bytes if payload_bytes is not None else len(raw_value)
        stream_id = settings.kafka_stream_id
        body = json.dumps(
            {
                "quarantined": True,
                "reason": error_type,
                "signal": signal,
                "stage": stage,
                "stream_id": stream_id,
                "source_topic": source_topic,
                "source_partition": source_partition,
                "source_offset": source_offset,
                "payload_bytes": size,
                "payload_omitted": True,
            },
            separators=(",", ":"),
        ).encode("utf-8")

        headers = [
            ("x-metis-error-type", error_type.encode("utf-8")),
            ("x-metis-signal", signal.encode("utf-8")),
            ("x-metis-dlq-stage", stage.encode("utf-8")),
            ("x-metis-stream-id", stream_id.encode("utf-8")),
            ("x-metis-source-topic", source_topic.encode("utf-8")),
            ("x-metis-source-partition", str(source_partition).encode("utf-8")),
            ("x-metis-source-offset", str(source_offset).encode("utf-8")),
            ("x-metis-payload-omitted", b"true"),
        ]
        timeout_sec = max(0.5, float(settings.stream_publish_timeout_sec))
        try:
            await asyncio.wait_for(
                self._producer.send_and_wait(
                    settings.kafka_dlq_topic,
                    value=body,
                    headers=headers,
                ),
                timeout=timeout_sec,
            )
            self.dlq_published += 1
            if self._on_dlq is not None:
                try:
                    self._on_dlq(
                        error_type=error_type,
                        source_topic=source_topic,
                        source_partition=source_partition,
                        source_offset=source_offset,
                        payload_bytes=size,
                        org_id=org_id,
                        signal=signal,
                    )
                except Exception as cb_exc:  # noqa: BLE001
                    logger.debug("DLQ telemetry callback failed (%s)", type(cb_exc).__name__)
            return True
        except Exception as exc:  # noqa: BLE001
            self.connected = False
            logger.error("Failed to publish record to DLQ (%s)", type(exc).__name__)
            return False


class StreamTopicIdentityError(RuntimeError):
    """The broker identity could not be verified against its replay ledger."""


class _GenerationFencedConsumer(AIOKafkaConsumer):
    async def topic_identities(self, topics: Collection[str]) -> dict[str, TopicIdentity]:
        node = self._client.get_random_node()
        try:
            response = await self._client.send(node, TopicIdentityRequest(topics))
        except (IncompatibleBrokerVersion, NotImplementedError) as exc:
            raise StreamTopicIdentityError("The broker must support Kafka Metadata v10 topic IDs") from exc
        if not response.cluster_id:
            raise StreamTopicIdentityError("The broker did not provide a cluster ID")
        identities = {}
        for error_code, name, topic_id, *_ in response.topics:
            if name not in topics:
                continue
            if error_code:
                raise for_code(error_code)()
            if not topic_id.int:
                raise StreamTopicIdentityError(f"The broker did not provide a topic ID for {name}")
            identities[name] = (response.cluster_id, topic_id)
        if set(identities) != set(topics):
            raise KafkaError("Broker metadata did not contain all requested topics")
        return identities

    async def committed_offsets(self, partitions: list[TopicPartition]) -> dict[TopicPartition, int]:
        offsets = await self._coordinator.fetch_committed_offsets(partitions)
        return {tp: entry.offset for tp, entry in offsets.items() if entry.offset >= 0}

    async def commit_partition(self, tp: TopicPartition, next_offset: int) -> bool:
        coordinator = self._coordinator
        subscription = self._subscription.subscription
        assignment = subscription.assignment if subscription is not None else None
        if assignment is None or not assignment.active or tp not in assignment.tps:
            return False

        generation, member_id = coordinator.generation, coordinator.member_id
        if generation < 0 or not member_id:
            return False

        # aiokafka's public commit reads the live generation after awaiting the coordinator
        # and commit lock. Carry the original membership in the Kafka request so the broker
        # also fences a rebalance that happens while the request is being sent.
        request = OffsetCommitRequest(
            coordinator.group_id,
            generation,
            member_id,
            OffsetCommitRequest.DEFAULT_RETENTION_TIME,
            [(tp.topic, [(tp.partition, next_offset, "")])],
        )
        await coordinator.ensure_coordinator_known()
        async with coordinator._commit_lock:
            if not assignment.active or (coordinator.generation, coordinator.member_id) != (
                generation, member_id
            ):
                return False
            response = await coordinator._send_req(request)

        for topic, partitions in response.topics:
            for partition, error_code in partitions:
                if (topic, partition) != (tp.topic, tp.partition):
                    continue
                error = for_code(error_code)
                if error is NoError:
                    return True
                if error in (IllegalGenerationError, UnknownMemberIdError, RebalanceInProgressError):
                    if assignment.active:
                        coordinator.request_rejoin()
                    raise CommitFailedError("Broker rejected the offset commit for this assignment")
                if error in (
                    GroupCoordinatorNotAvailableError, NotCoordinatorForGroupError, RequestTimedOutError,
                ):
                    coordinator.coordinator_dead()
                raise error()
        raise KafkaError("Offset commit response did not include the requested partition")


@dataclass(frozen=True, slots=True)
class PartitionProgress:
    generation: int
    next_offset: int
    lag_records: int
    sampled_at: float
    stalled_since: float
    estimated_drain_seconds: float | None

    @property
    def stalled_seconds(self) -> float:
        return round(self.sampled_at - self.stalled_since, 2)


class RedpandaConsumerWorker:
    """Rebalance-safe consumer group draining Redpanda into PostgreSQL with isolation and DLQ."""

    def __init__(
        self,
        flush_fn: Callable[..., Awaitable[None]],
        producer: RedpandaProducer,
        *,
        on_fatal: Callable[[Exception], None] | None = None,
        checkpoint_lookup: Callable[[str, str, int], Awaitable[int | None]] | None = None,
        bind_topic_identities: Callable[[str, dict[str, TopicIdentity]], Awaitable[None]] | None = None,
    ) -> None:
        self._flush_fn = flush_fn
        self._producer = producer
        self._on_fatal = on_fatal
        self._checkpoint_lookup = checkpoint_lookup
        self._bind_topic_identities = bind_topic_identities
        self._topic_identities: dict[str, TopicIdentity] = {}
        self._verified_partitions: dict[TopicPartition, int | None] = {}
        self._expected_offsets: dict[TopicPartition, int] = {}
        self.retention_gap_detected = False
        self._last_retention_gap_end: dict[TopicPartition, int] = {}
        self._consumer: _GenerationFencedConsumer | None = None
        self._rebalance_tracker = _RebalanceTracker(self._prune_revoked_partitions)
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.connected: bool = False
        self.messages_consumed: int = 0
        self.dlq_routed: int = 0
        self.offset_commit_failures: int = 0
        self.fatal_error: str | None = None
        self._partition_unprocessed_since: dict[Any, float] = {}
        self.partition_progress: dict[TopicPartition, PartitionProgress] = {}

    def _prune_revoked_partitions(self, revoked: set[TopicPartition]) -> None:
        for tp in revoked:
            self._verified_partitions.pop(tp, None)
            self._expected_offsets.pop(tp, None)
            self._last_retention_gap_end.pop(tp, None)
            self._partition_unprocessed_since.pop(tp, None)
            self.partition_progress.pop(tp, None)

    def _record_retention_gap(self, tp: TopicPartition, expected: int, available: int) -> None:
        if available <= expected or available <= self._last_retention_gap_end.get(tp, -1):
            return
        self.retention_gap_detected = True
        self._last_retention_gap_end[tp] = available
        logger.error(
            "Broker offsets unavailable for %s: expected next offset %d, earliest available %d",
            tp, expected, available,
        )
        emit_cloudwatch_metrics({"WorkerRetentionGapDetected": 1})
        emit_cloudwatch_metrics(
            {"WorkerUnavailableOffsets": available - expected},
            Topic=tp.topic, Partition=str(tp.partition),
        )

    async def sample_partition_progress(self) -> None:
        """Measure backlog against committed offsets, which advance after database writes."""
        consumer = self._consumer
        assignments = self._rebalance_tracker.partition_generation.copy()
        if consumer is None or not assignments:
            self.partition_progress = {}
            return

        partitions = list(assignments)
        async with asyncio.timeout(5):
            committed = await consumer.committed_offsets(partitions)
            starts = await consumer.beginning_offsets(partitions)
            ends = await consumer.end_offsets(partitions)

        now = time.monotonic()
        samples: dict[TopicPartition, PartitionProgress] = {}
        for tp, generation in assignments.items():
            if self._rebalance_tracker.partition_generation.get(tp) != generation:
                continue
            start = starts[tp]
            group_offset = committed.get(tp)
            if group_offset is not None and self._verified_partitions.get(tp) == generation:
                group_offset = max(group_offset, self._expected_offsets.get(tp, group_offset))
            missing_offsets = group_offset is not None and group_offset < start
            if missing_offsets:
                self._record_retention_gap(tp, group_offset, start)
            next_offset = max(start, group_offset if group_offset is not None else start)
            lag = max(0, ends[tp] - next_offset)
            previous = self.partition_progress.get(tp)
            stalled_since = now
            drain = None
            if previous is not None and previous.generation == generation and lag > 0:
                if previous.lag_records > 0 and previous.next_offset == next_offset:
                    stalled_since = previous.stalled_since
                if previous.lag_records > lag and not missing_offsets:
                    drain = round(lag * (now - previous.sampled_at) / (previous.lag_records - lag), 2)
            samples[tp] = PartitionProgress(generation, next_offset, lag, now, stalled_since, drain)
        self.partition_progress = samples

    @property
    def task(self) -> asyncio.Task[None] | None:
        return self._task

    @property
    def oldest_unprocessed_event_age_sec(self) -> float | None:
        if not self._partition_unprocessed_since:
            return None
        oldest = min(self._partition_unprocessed_since.values())
        return round(max(0.0, time.time() - oldest), 2)

    @property
    def healthy(self) -> bool:
        if self.fatal_error is not None:
            return False
        if self._task is not None and self._task.done() and not self._stop_event.is_set():
            return False
        age = self.oldest_unprocessed_event_age_sec
        if age is not None and age >= settings.worker_stall_threshold_sec:
            return False
        return self.connected

    def progress_status(self) -> dict[str, Any]:
        age = self.oldest_unprocessed_event_age_sec
        if self.fatal_error is not None or (
            self._task is not None and self._task.done() and not self._stop_event.is_set()
        ):
            state = "unhealthy"
        elif not self.connected:
            state = "disconnected"
        elif age is not None and age >= settings.worker_stall_threshold_sec:
            state = "stalled"
        elif age is not None:
            state = "catching_up"
        else:
            state = "idle"
        return {
            "worker_state": state,
            "healthy": self.healthy,
            "stream_connected": self.connected,
            "messages_consumed": self.messages_consumed,
            "dlq_count": self._producer.dlq_published,
            "offset_commit_failures": self.offset_commit_failures,
            "retention_gap_detected": self.retention_gap_detected,
            "oldest_unprocessed_event_age_sec": age,
            "fatal_error": self.fatal_error,
        }

    async def start(self) -> None:
        self._consumer = _GenerationFencedConsumer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id=settings.kafka_consumer_group,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=settings.ingest_batch_size,
            client_id="metis-ingest-worker",
            **_kafka_security_kwargs(),
        )
        topics = list(
            dict.fromkeys([
                settings.kafka_usage_topic,
                settings.kafka_metrics_topic,
                settings.kafka_content_topic,
            ])
        )
        self._consumer.subscribe(
            topics,
            listener=self._rebalance_tracker,
        )
        try:
            await self._consumer.start()
            await self._verify_topic_identities(topics)
        except BaseException:
            await self._consumer.stop()
            self._consumer = None
            raise
        self.connected = True
        self.fatal_error = None
        self._stop_event.clear()
        self._task = asyncio.create_task(self._supervised_run(), name="metis-redpanda-consumer")
        logger.info(
            "Redpanda consumer started (group=%s, topics=%s, stream_id=%s)",
            settings.kafka_consumer_group,
            ",".join(topics),
            settings.kafka_stream_id,
        )

    async def stop(self) -> None:
        self._stop_event.set()
        timeout = max(2.0, float(settings.worker_shutdown_timeout_sec))
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=timeout)
            except TimeoutError:
                logger.error("Consumer task did not exit within %.1fs; cancelling", timeout)
                self._task.cancel()
                try:
                    await asyncio.wait_for(self._task, timeout=2.0)
                except (asyncio.CancelledError, TimeoutError):
                    pass
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ignoring consumer task exception on stop (%s)", type(exc).__name__)
            finally:
                self._task = None
        if self._consumer is not None:
            try:
                await asyncio.wait_for(self._consumer.stop(), timeout=min(5.0, timeout))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Timed out or failed stopping consumer (%s)", type(exc).__name__)
            finally:
                self._consumer = None
                self.connected = False

    async def _supervised_run(self) -> None:
        try:
            await self._run()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.fatal_error = type(exc).__name__
            self.connected = False
            logger.error("Fatal error in Redpanda consumer task: %s", self.fatal_error)
            if isinstance(exc, StreamTopicIdentityError):
                logger.error("%s", exc)
            if self._on_fatal is not None:
                self._on_fatal(exc)
            raise

    async def _call_flush(self, entries: list[_DecodedRecord]) -> None:
        items = [item for entry in entries for item in entry.items]
        sources = [entry.source for entry in entries for _ in entry.items]
        try:
            await self._flush_fn(items, stream_sources=sources)
        except TypeError as exc:
            # Backwards-compatible fallback for simple test flush_fn(items) callables
            if "stream_sources" in str(exc):
                await self._flush_fn(items)
            else:
                raise

    async def _flush_with_isolation(
        self,
        entries: list[_DecodedRecord],
        *,
        max_retries: int,
    ) -> tuple[set[int], dict[int, str], bool]:
        """Flush decoded entries, isolating single poison records via binary split.

        Returns `(flushed_offsets, quarantined_errors_by_offset, hit_infra_error)`.
        If `hit_infra_error` is True, the caller must seek back and retry later without
        advancing past unhandled records or DLQ'ing healthy data.
        """
        if not entries:
            return set(), {}, False

        last_exc: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                await self._call_flush(entries)
                self.messages_consumed += sum(len(entry.items) for entry in entries)
                return {e.record.offset for e in entries}, {}, False
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if _is_record_specific_db_error(exc):
                    # Deterministic record-specific error: do not waste retries on the whole batch
                    break
                logger.warning(
                    "DB flush attempt %d/%d failed for %d streamed items (%s)",
                    attempt,
                    max_retries,
                    len(entries),
                    type(exc).__name__,
                )
                if attempt < max_retries:
                    await asyncio.sleep(min(2.0**attempt, 8.0))

        assert last_exc is not None
        if not _is_record_specific_db_error(last_exc):
            # Transient DB outage, schema mismatch, or unexpected app error: never DLQ healthy records
            return set(), {}, True

        if len(entries) == 1:
            rec = entries[0].record
            return set(), {rec.offset: f"flush:{type(last_exc).__name__}"}, False

        mid = len(entries) // 2
        left_flushed, left_quarantined, left_infra = await self._flush_with_isolation(
            entries[:mid], max_retries=max_retries
        )
        if left_infra:
            return left_flushed, left_quarantined, True
        right_flushed, right_quarantined, right_infra = await self._flush_with_isolation(
            entries[mid:], max_retries=max_retries
        )
        return (
            left_flushed | right_flushed,
            {**left_quarantined, **right_quarantined},
            right_infra,
        )

    async def _commit_partition_offset(
        self,
        tp: Any,
        next_offset: int,
        *,
        expected_gen: int | None = None,
    ) -> bool:
        assert self._consumer is not None
        if not _is_partition_owned(
            self._consumer, tp, self._rebalance_tracker, expected_gen=expected_gen
        ):
            logger.info(
                "Skipping commit for stale/revoked partition %s (offset=%d, expected_gen=%s)",
                tp,
                next_offset,
                expected_gen,
            )
            return False
        try:
            committed = await self._consumer.commit_partition(tp, next_offset)
            if committed and tp in self._verified_partitions and self._verified_partitions[tp] == expected_gen:
                self._expected_offsets[tp] = next_offset
            return committed
        except (CommitFailedError, IllegalStateError) as exc:
            self.offset_commit_failures += 1
            if self._rebalance_tracker.partition_generation.get(tp) == expected_gen:
                self._rebalance_tracker.revoked.add(tp)
                self._rebalance_tracker.partition_generation.pop(tp, None)
                self._prune_revoked_partitions({tp})
            logger.warning(
                "Offset commit failed for %s at offset %d (%s); partition will resume from last committed offset",
                tp,
                next_offset,
                type(exc).__name__,
            )
            return False
        except Exception as exc:  # noqa: BLE001
            self.offset_commit_failures += 1
            self.connected = False
            logger.warning(
                "Failed to commit Redpanda offset %d for %s (%s)",
                next_offset,
                tp,
                type(exc).__name__,
            )
            return False

    async def _process_partition_records(
        self,
        tp: Any,
        recs: list[Any],
        *,
        max_retries: int,
        expected_gen: int | None = None,
    ) -> bool:
        """Process a single partition's records with isolation, DLQ, and explicit offset commit.

        Returns True if the partition experienced a retryable infrastructure error (caller should back off).
        """
        assert self._consumer is not None
        if not recs or not _is_partition_owned(
            self._consumer, tp, self._rebalance_tracker, expected_gen=expected_gen
        ):
            self._partition_unprocessed_since.pop(tp, None)
            return False

        stream_id = settings.kafka_stream_id
        verify_checkpoint = self._checkpoint_lookup is not None and (
            tp not in self._verified_partitions or self._verified_partitions[tp] != expected_gen
        )
        first_offset = recs[0].offset
        expected = self._expected_offsets.get(tp)
        if verify_checkpoint or (expected is not None and first_offset > expected):
            try:
                available = None
                if verify_checkpoint:
                    highest = await self._verify_stream_checkpoint(tp, stream_id)
                    async with asyncio.timeout(5):
                        committed = await self._consumer.committed_offsets([tp])
                    # The group commit is the contiguous checkpoint. PostgreSQL's
                    # highest applied offset is a fallback when there is no group commit.
                    expected = committed.get(tp, highest + 1 if highest is not None else first_offset)
                if expected is not None and first_offset > expected:
                    async with asyncio.timeout(5):
                        available = (await self._consumer.beginning_offsets([tp]))[tp]
            except (asyncpg.PostgresError, KafkaError, OSError, TimeoutError) as exc:
                logger.warning("Could not verify stream checkpoint for %s (%s)", tp, type(exc).__name__)
                now = time.time()
                self._partition_unprocessed_since.setdefault(tp, now - (_record_age_seconds(recs[0], now) or 0))
                _safe_seek(self._consumer, tp, recs[0].offset, self._rebalance_tracker, expected_gen=expected_gen)
                return True
            if not _is_partition_owned(self._consumer, tp, self._rebalance_tracker, expected_gen=expected_gen):
                return False
            self._verified_partitions[tp] = expected_gen
            if expected is not None:
                if available is not None and available > expected:
                    self._record_retention_gap(tp, expected, available)
                    expected = available
                self._expected_offsets[tp] = expected

        decoded_entries: list[_DecodedRecord] = []
        malformed_by_offset: dict[int, str] = {}
        verified_orgs: dict[int, UUID] = {}

        for rec in recs:
            try:
                items = _verify_record(rec)
                if settings.metis_stream_signing_secret and items:
                    verified_orgs[rec.offset] = items[0].org_id
                src = StreamSource(
                    stream_id=stream_id,
                    topic=rec.topic,
                    partition=rec.partition,
                    offset=rec.offset,
                )
                decoded_entries.append(_DecodedRecord(record=rec, items=items, source=src))
            except Exception as exc:  # noqa: BLE001
                malformed_by_offset[rec.offset] = f"deserialize:{type(exc).__name__}"

        flushed_offsets: set[int] = set()
        quarantined_by_offset: dict[int, str] = {}
        hit_infra_error = False

        if decoded_entries:
            flushed_offsets, quarantined_by_offset, hit_infra_error = (
                await self._flush_with_isolation(decoded_entries, max_retries=max_retries)
            )

        if hit_infra_error:
            first_offset = recs[0].offset
            logger.error(
                "Infrastructure/DB error on %s; preserving records from offset %d and seeking back",
                tp,
                first_offset,
            )
            now_epoch = time.time()
            rec_age = _record_age_seconds(recs[0], now_epoch)
            self._partition_unprocessed_since.setdefault(
                tp, now_epoch - rec_age if rec_age is not None else now_epoch
            )
            _safe_seek(
                self._consumer, tp, first_offset, self._rebalance_tracker, expected_gen=expected_gen
            )
            return True

        # Walk records in contiguous offset order, advancing past quarantined/malformed records
        # ONLY after the broker acknowledges the DLQ write.
        contiguous_next_offset: int | None = None
        blocked_offset: int | None = None

        for rec in recs:
            if not _is_partition_owned(
                self._consumer, tp, self._rebalance_tracker, expected_gen=expected_gen
            ):
                self._partition_unprocessed_since.pop(tp, None)
                return False

            if rec.offset in flushed_offsets:
                contiguous_next_offset = rec.offset + 1
                continue

            if rec.offset in malformed_by_offset:
                err_type = malformed_by_offset[rec.offset]
                logger.warning(
                    "Quarantining malformed stream record (%s, partition=%d, offset=%d)",
                    err_type,
                    rec.partition,
                    rec.offset,
                )
                ok = await self._producer.publish_dlq(
                    rec.value or b"",
                    error_type=err_type,
                    source_topic=rec.topic,
                    source_partition=rec.partition,
                    source_offset=rec.offset,
                )
                if ok:
                    self.dlq_routed += 1
                    contiguous_next_offset = rec.offset + 1
                else:
                    blocked_offset = rec.offset
                    break
                continue

            if rec.offset in quarantined_by_offset:
                err_type = quarantined_by_offset[rec.offset]
                logger.warning(
                    "Quarantining failing stream record (%s, partition=%d, offset=%d)",
                    err_type,
                    rec.partition,
                    rec.offset,
                )
                ok = await self._producer.publish_dlq(
                    rec.value or b"",
                    error_type=err_type,
                    source_topic=rec.topic,
                    source_partition=rec.partition,
                    source_offset=rec.offset,
                    org_id=verified_orgs.get(rec.offset),
                )
                if ok:
                    self.dlq_routed += 1
                    contiguous_next_offset = rec.offset + 1
                else:
                    blocked_offset = rec.offset
                    break
                continue

            blocked_offset = rec.offset
            break

        if contiguous_next_offset is not None:
            await self._commit_partition_offset(
                tp, contiguous_next_offset, expected_gen=expected_gen
            )

        if blocked_offset is not None:
            logger.error(
                "Partition %s blocked at offset %d (DLQ publish failed); seeking back",
                tp,
                blocked_offset,
            )
            now_epoch = time.time()
            self._partition_unprocessed_since.setdefault(tp, now_epoch)
            _safe_seek(
                self._consumer,
                tp,
                blocked_offset,
                self._rebalance_tracker,
                expected_gen=expected_gen,
            )
            return True

        self._partition_unprocessed_since.pop(tp, None)
        return False

    async def _verify_stream_checkpoint(self, tp: TopicPartition, stream_id: str) -> int | None:
        assert self._consumer is not None and self._checkpoint_lookup is not None
        broker_end = self._consumer.highwater(tp)
        highest = await self._checkpoint_lookup(stream_id, tp.topic, tp.partition)
        if highest is None or (broker_end is not None and broker_end > highest):
            return highest
        # The fetch response can lag a commit from the previous group assignment.
        async with asyncio.timeout(5):
            fresh_end = (await self._consumer.end_offsets([tp]))[tp]
        if fresh_end <= highest:
            logger.error(
                "Broker end offset %d is behind PostgreSQL checkpoint %d for %s. "
                "Verify the topic generation and KAFKA_STREAM_ID before replaying.",
                fresh_end,
                highest,
                tp,
            )
            raise StreamCheckpointAheadError("The broker's end offset is behind the persisted stream checkpoint")
        return highest

    async def _verify_topic_identities(self, topics: Collection[str]) -> None:
        if self._bind_topic_identities is None:
            return
        assert self._consumer is not None
        async with asyncio.timeout(5):
            current = await self._consumer.topic_identities(topics)
            missing = {}
            for topic, identity in current.items():
                if topic not in self._topic_identities:
                    missing[topic] = identity
                elif self._topic_identities[topic] != identity:
                    raise StreamTopicIdentityError(
                        f"Broker identity changed for {topic}. Verify the broker and configure a new "
                        "KAFKA_STREAM_ID and consumer group before replaying a replacement topic."
                    )
            if missing:
                await self._bind_topic_identities(settings.kafka_stream_id, missing)
                self._topic_identities.update(missing)

    async def _run(self) -> None:
        assert self._consumer is not None
        timeout_ms = max(200, int(settings.ingest_flush_interval_sec * 1000))
        max_retries = max(1, settings.stream_max_retries)

        while not self._stop_event.is_set():
            try:
                records_by_tp = await self._consumer.getmany(
                    timeout_ms=timeout_ms,
                    max_records=settings.ingest_batch_size,
                )
                self.connected = True
            except asyncio.CancelledError:
                raise
            except (KafkaError, OSError, TimeoutError) as exc:
                self.connected = False
                logger.warning("Redpanda poll error (%s); retrying shortly", type(exc).__name__)
                await asyncio.sleep(1.0)
                continue

            if not records_by_tp:
                continue

            poll_generations = {
                tp: self._rebalance_tracker.partition_generation.get(tp)
                for tp in records_by_tp
            }
            try:
                # Check after fetching and before writing. Topic recreation does not
                # necessarily revoke an existing assignment for a reused topic name.
                if self._bind_topic_identities is not None:
                    await self._verify_topic_identities({tp.topic for tp in records_by_tp})
            except (asyncpg.PostgresError, KafkaError, OSError, TimeoutError) as exc:
                self.connected = False
                logger.warning("Broker identity check unavailable (%s); preserving batch", type(exc).__name__)
                now = time.time()
                for tp, recs in records_by_tp.items():
                    if recs:
                        self._partition_unprocessed_since.setdefault(tp, now)
                        _safe_seek(
                            self._consumer, tp, recs[0].offset, self._rebalance_tracker,
                            expected_gen=poll_generations[tp],
                        )
                await asyncio.sleep(1)
                continue
            needs_backoff = False
            for tp, recs in records_by_tp.items():
                if self._stop_event.is_set():
                    break
                if await self._process_partition_records(
                    tp,
                    recs,
                    max_retries=max_retries,
                    expected_gen=poll_generations.get(tp),
                ):
                    needs_backoff = True

            if needs_backoff and not self._stop_event.is_set():
                await asyncio.sleep(1.5)
