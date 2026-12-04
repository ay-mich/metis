from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID


@dataclass(slots=True)
class ApiEvent:
    org_id: UUID
    occurred_at: datetime
    session_id: str
    user_identifier: str
    account_uuid: str | None
    team_name: str
    agent_type: str
    client_surface: str
    client_version: str | None
    model: str
    event_type: str  # 'api_request' | 'api_error'
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    cost_usd: Decimal | None
    duration_ms: int
    status_code: int | None = None
    error_type: str | None = None
    reasoning_tokens: int = 0
    event_id: bytes | None = None


@dataclass(slots=True)
class ToolEvent:
    org_id: UUID
    occurred_at: datetime
    session_id: str
    user_identifier: str
    account_uuid: str | None
    team_name: str
    client_surface: str
    tool_name: str
    decision: str | None
    success: bool | None
    duration_ms: int
    agent_type: str = "claude_code"
    event_id: bytes | None = None


@dataclass(slots=True)
class ActivityMetric:
    org_id: UUID
    occurred_at: datetime
    session_id: str | None
    user_identifier: str
    account_uuid: str | None
    team_name: str
    client_surface: str
    metric_name: str  # sessions | active_time_sec | loc_added | loc_removed | commits | prs
    value: float
    agent_type: str = "claude_code"
    event_id: bytes | None = None


@dataclass(slots=True)
class SeatPing:
    org_id: UUID
    occurred_at: datetime
    user_identifier: str
    account_uuid: str | None
    team_name: str
    event_id: bytes | None = None


@dataclass(slots=True)
class KeyUsageEvent:
    key_id: UUID
    org_id: UUID
    occurred_at: datetime
    signal: str  # 'logs' | 'metrics' | 'traces'
    status_code: int
    duration_ms: int
    bytes_received: int
    events_count: int
    is_error: bool


@dataclass(slots=True)
class SchemaObservation:
    """Privacy-safe OTLP schema discovery record (names/keys only — never values)."""

    org_id: UUID
    signal: str  # 'logs' | 'metrics' | 'traces'
    item_name: str
    attr_key: str = ""
    temporality: str = ""
    status: str = "unmapped"  # 'unmapped' | 'cumulative_rejected' | 'zero_token_event'
    count: int = 1
    agent_type: str = "unknown"
    unit: str = ""
    point_kind: str = ""


@dataclass(slots=True)
class GenAiMetricPoint:
    org_id: UUID
    occurred_at: datetime
    started_at: datetime
    series_id: bytes
    agent_type: str
    team_name: str
    model: str
    metric_name: str
    source_metric: str
    cumulative: bool
    total: float
    bounds: tuple[float, ...]
    bucket_counts: tuple[int, ...]
    event_id: bytes | None = None


@dataclass(slots=True)
class ContentCapture:
    org_id: UUID
    occurred_at: datetime
    session_id: str
    user_identifier: str
    team_name: str
    agent_type: str
    model: str
    capture_type: str  # 'prompt' | 'response' | 'tool_call' | 'exchange'
    tool_name: str | None = None
    prompt_text: str | None = None
    response_text: str | None = None
    tool_arguments: str | None = None
    content_bytes: int = 0
    event_id: bytes | None = None
    capture_generation: int | None = None
    has_sensitive_pattern: bool = False


@dataclass(slots=True, frozen=True)
class StreamSource:
    stream_id: str
    topic: str
    partition: int
    offset: int


IngestItem = ApiEvent | ToolEvent | ActivityMetric | SeatPing | GenAiMetricPoint | ContentCapture
