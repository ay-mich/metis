from __future__ import annotations

import asyncio
import json
import logging
import math
import ssl
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import asyncpg
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import KafkaError, TopicAlreadyExistsError

from metis.config import settings
from metis.models import (
    ActivityMetric,
    ApiEvent,
    IngestItem,
    SeatPing,
    ToolEvent,
)

logger = logging.getLogger("metis.ingest.stream")

_MAX_INT32 = 2_147_483_647
_MAX_COST_USD_EXCLUSIVE = Decimal("999999.9999995")
_MAX_METRIC_VALUE = 1_000_000_000.0

_TRANSIENT_DB_ERRORS = (
    asyncpg.PostgresConnectionError,
    asyncpg.TooManyConnectionsError,
    asyncpg.CannotConnectNowError,
    asyncpg.DeadlockDetectedError,
    asyncpg.SerializationError,
    ConnectionError,
    OSError,
    TimeoutError,
)


def _is_transient_db_error(exc: Exception) -> bool:
    return isinstance(exc, _TRANSIENT_DB_ERRORS)


def _cap_str(val: Any, max_len: int) -> str:
    return str(val)[:max_len]


def _opt_cap_str(val: Any, max_len: int) -> str | None:
    return str(val)[:max_len] if val is not None else None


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


def _seek_batch_start(consumer: Any, records_by_tp: dict[Any, list[Any]]) -> None:
    if not hasattr(consumer, "seek"):
        return
    for tp, recs in records_by_tp.items():
        if recs:
            consumer.seek(tp, recs[0].offset)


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


def serialize_item(item: IngestItem) -> bytes:
    """Serialize an already privacy-filtered IngestItem to compact JSON bytes."""
    event_id_hex = item.event_id.hex() if item.event_id else None
    if isinstance(item, ApiEvent):
        payload: dict[str, Any] = {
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
    elif isinstance(item, ToolEvent):
        payload = {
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
    elif isinstance(item, ActivityMetric):
        payload = {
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
    elif isinstance(item, SeatPing):
        payload = {
            "kind": "seat_ping",
            "org_id": str(item.org_id),
            "occurred_at": item.occurred_at.astimezone(UTC).isoformat(),
            "user_identifier": item.user_identifier,
            "account_uuid": item.account_uuid,
            "team_name": item.team_name,
            "event_id": event_id_hex,
        }
    else:
        raise TypeError(f"Unsupported IngestItem type: {type(item).__name__}")

    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def deserialize_item(raw: bytes) -> IngestItem:
    """Deserialize a JSON envelope from Redpanda back into a typed IngestItem."""
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("Stream payload must be a JSON object")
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
            session_id=_cap_str(data["session_id"], 256),
            user_identifier=_cap_str(data["user_identifier"], 256),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256),
            team_name=_cap_str(data["team_name"], 120),
            agent_type=str(data["agent_type"]),
            client_surface=str(data["client_surface"]),
            client_version=_opt_cap_str(data.get("client_version"), 64),
            model=_cap_str(data["model"], 128),
            event_type=str(data["event_type"]),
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
            error_type=data.get("error_type"),
            reasoning_tokens=_bounded_int(
                data.get("reasoning_tokens", 0), field="reasoning_tokens"
            ),
            event_id=event_id,
        )
    if kind == "tool_event":
        return ToolEvent(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_cap_str(data["session_id"], 256),
            user_identifier=_cap_str(data["user_identifier"], 256),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256),
            team_name=_cap_str(data["team_name"], 120),
            client_surface=str(data["client_surface"]),
            tool_name=_cap_str(data["tool_name"], 128),
            decision=data.get("decision"),
            success=data.get("success"),
            duration_ms=_bounded_int(data["duration_ms"], field="duration_ms"),
            agent_type=str(data.get("agent_type", "claude_code")),
            event_id=event_id,
        )
    if kind == "activity_metric":
        return ActivityMetric(
            org_id=org_id,
            occurred_at=occurred_at,
            session_id=_opt_cap_str(data.get("session_id"), 256),
            user_identifier=_cap_str(data["user_identifier"], 256),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256),
            team_name=_cap_str(data["team_name"], 120),
            client_surface=str(data["client_surface"]),
            metric_name=str(data["metric_name"]),
            value=_parse_metric_value(data["value"]),
            agent_type=str(data.get("agent_type", "claude_code")),
            event_id=event_id,
        )
    if kind == "seat_ping":
        return SeatPing(
            org_id=org_id,
            occurred_at=occurred_at,
            user_identifier=_cap_str(data["user_identifier"], 256),
            account_uuid=_opt_cap_str(data.get("account_uuid"), 256),
            team_name=_cap_str(data["team_name"], 120),
            event_id=event_id,
        )
    raise ValueError(f"Unknown stream event kind: {kind!r}")


async def ensure_redpanda_topics() -> None:
    """Idempotently create the primary telemetry and DLQ topics on Redpanda/Kafka."""
    if not settings.kafka_auto_create_topics:
        return
    admin = AIOKafkaAdminClient(
        bootstrap_servers=settings.kafka_bootstrap_servers,
        client_id="metis-admin",
        **_kafka_security_kwargs(),
    )
    try:
        await admin.start()
        topics = [
            NewTopic(
                name=settings.kafka_events_topic,
                num_partitions=settings.kafka_events_partitions,
                replication_factor=settings.kafka_replication_factor,
            ),
            NewTopic(
                name=settings.kafka_dlq_topic,
                num_partitions=settings.kafka_dlq_partitions,
                replication_factor=settings.kafka_replication_factor,
            ),
        ]
        try:
            await admin.create_topics(new_topics=topics, validate_only=False)
            logger.info(
                "Created Redpanda topics: %s, %s",
                settings.kafka_events_topic,
                settings.kafka_dlq_topic,
            )
        except TopicAlreadyExistsError:
            pass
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

    def __init__(self) -> None:
        self._producer: AIOKafkaProducer | None = None
        self.connected: bool = False
        self.messages_published: int = 0
        self.dlq_published: int = 0

    async def start(self) -> None:
        await ensure_redpanda_topics()
        self._producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            acks="all",
            compression_type="gzip",
            enable_idempotence=True,
            linger_ms=5,
            client_id="metis-ingest-edge",
            **_kafka_security_kwargs(),
        )
        await self._producer.start()
        self.connected = True
        logger.info(
            "Redpanda producer connected to %s (topic=%s)",
            settings.kafka_bootstrap_servers,
            settings.kafka_events_topic,
        )

    async def stop(self) -> None:
        if self._producer is not None:
            try:
                await self._producer.flush()
                await self._producer.stop()
            finally:
                self._producer = None
                self.connected = False

    async def publish_many(self, items: list[IngestItem]) -> bool:
        """Publish sanitized items partitioned by org_id and await broker durability."""
        if not items:
            return True
        if self._producer is None:
            return False

        topic = settings.kafka_events_topic
        futures = []
        try:
            for item in items:
                key = str(item.org_id).encode("utf-8")
                value = serialize_item(item)
                fut = await self._producer.send(topic, value=value, key=key)
                futures.append(fut)
            await asyncio.gather(*futures)
            self.connected = True
            self.messages_published += len(items)
            return True
        except (KafkaError, OSError, TimeoutError) as exc:
            self.connected = False
            logger.error(
                "Failed to publish %d items to Redpanda (%s)",
                len(items),
                type(exc).__name__,
            )
            return False

    async def publish_dlq(
        self,
        raw_value: bytes,
        *,
        error_type: str,
        source_topic: str,
        source_partition: int,
        source_offset: int,
    ) -> bool:
        """Route a poison or unflushable message to the Dead-Letter Queue topic."""
        if self._producer is None:
            return False
        headers = [
            ("x-metis-error-type", error_type.encode("utf-8")),
            ("x-metis-source-topic", source_topic.encode("utf-8")),
            ("x-metis-source-partition", str(source_partition).encode("utf-8")),
            ("x-metis-source-offset", str(source_offset).encode("utf-8")),
        ]
        try:
            await self._producer.send_and_wait(
                settings.kafka_dlq_topic,
                value=raw_value,
                headers=headers,
            )
            self.dlq_published += 1
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to publish record to DLQ (%s)", type(exc).__name__)
            return False


class RedpandaConsumerWorker:
    """Durable consumer group draining Redpanda into PostgreSQL with retries and DLQ."""

    def __init__(
        self,
        flush_fn: Callable[[list[IngestItem]], Awaitable[None]],
        producer: RedpandaProducer,
    ) -> None:
        self._flush_fn = flush_fn
        self._producer = producer
        self._consumer: AIOKafkaConsumer | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.connected: bool = False
        self.messages_consumed: int = 0
        self.dlq_routed: int = 0

    async def start(self) -> None:
        self._consumer = AIOKafkaConsumer(
            settings.kafka_events_topic,
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id=settings.kafka_consumer_group,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=settings.ingest_batch_size,
            client_id="metis-ingest-worker",
            **_kafka_security_kwargs(),
        )
        await self._consumer.start()
        self.connected = True
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name="metis-redpanda-consumer")
        logger.info(
            "Redpanda consumer started (group=%s, topic=%s)",
            settings.kafka_consumer_group,
            settings.kafka_events_topic,
        )

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None
        if self._consumer is not None:
            try:
                await self._consumer.stop()
            finally:
                self._consumer = None
                self.connected = False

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
                break
            except Exception as exc:  # noqa: BLE001
                self.connected = False
                logger.warning("Redpanda poll error (%s); retrying shortly", type(exc).__name__)
                await asyncio.sleep(1.0)
                continue

            if not records_by_tp:
                continue

            raw_records = [rec for recs in records_by_tp.values() for rec in recs]
            items: list[IngestItem] = []
            valid_records = []
            malformed_records: list[tuple[Any, str]] = []
            all_handled = True

            for rec in raw_records:
                try:
                    items.append(deserialize_item(rec.value))
                    valid_records.append(rec)
                except Exception as exc:  # noqa: BLE001
                    malformed_records.append((rec, f"deserialize:{type(exc).__name__}"))

            if items:
                flushed = False
                last_exc: Exception | None = None
                for attempt in range(1, max_retries + 1):
                    try:
                        await self._flush_fn(items)
                        flushed = True
                        self.messages_consumed += len(items)
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_exc = exc
                        logger.warning(
                            "DB flush attempt %d/%d failed for %d streamed items (%s)",
                            attempt,
                            max_retries,
                            len(items),
                            type(exc).__name__,
                        )
                        if attempt < max_retries:
                            await asyncio.sleep(min(2.0**attempt, 8.0))

                if not flushed:
                    last_err = type(last_exc).__name__ if last_exc is not None else "unknown"
                    if last_exc is not None and _is_transient_db_error(last_exc):
                        logger.error(
                            "Transient DB error (%s) after %d attempts; preserving %d records and seeking back",
                            last_err,
                            max_retries,
                            len(valid_records),
                        )
                        _seek_batch_start(self._consumer, records_by_tp)
                        await asyncio.sleep(2.0)
                        continue

                    logger.error(
                        "Exhausted %d flush retries; routing %d records to DLQ (%s)",
                        max_retries,
                        len(valid_records),
                        last_err,
                    )
                    for rec in valid_records:
                        if await self._producer.publish_dlq(
                            rec.value or b"",
                            error_type=f"flush:{last_err}",
                            source_topic=rec.topic,
                            source_partition=rec.partition,
                            source_offset=rec.offset,
                        ):
                            self.dlq_routed += 1
                        else:
                            all_handled = False

            # Publish malformed records to DLQ only after transient DB errors are ruled out
            # so a DB outage seek-back never spams duplicate DLQ entries.
            for rec, err_type in malformed_records:
                logger.warning(
                    "Routing malformed stream record to DLQ (%s, partition=%d, offset=%d)",
                    err_type,
                    rec.partition,
                    rec.offset,
                )
                if await self._producer.publish_dlq(
                    rec.value or b"",
                    error_type=err_type,
                    source_topic=rec.topic,
                    source_partition=rec.partition,
                    source_offset=rec.offset,
                ):
                    self.dlq_routed += 1
                else:
                    all_handled = False

            if all_handled:
                try:
                    await self._consumer.commit()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to commit Redpanda offsets (%s)", type(exc).__name__)
            else:
                logger.error(
                    "One or more records could not be routed to DLQ; seeking back without committing"
                )
                _seek_batch_start(self._consumer, records_by_tp)
                await asyncio.sleep(1.0)
