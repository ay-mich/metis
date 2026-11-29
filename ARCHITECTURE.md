# Metis — System Architecture & MVP Plan

**Metis** is an open-source (Apache-2.0), privacy-first, self-hostable analytics dashboard for AI coding agents, starting with **Claude Code** (Terminal CLI & Desktop) on Team/Enterprise plans.

---

## 1. Core Design Principles

1. **Zero Proxy, Zero Friction**: Native OpenTelemetry (OTLP/HTTP) ingestion. Developers keep their exact Anthropic Team login, credentials, and workflow—no API proxy, no MITM certs, no latency added to LLM calls.
2. **Privacy-First by Construction**: Raw prompts, assistant responses, file contents, and tool arguments are never stored. Even if a developer misconfigures Claude Code to emit prompt text, Metis enforces a **strict server-side attribute allowlist** at the ingest boundary and discards all unapproved fields before persistence.
3. **Opinionated Over Generic**: Built specifically for engineering leaders managing AI coding seats (seat utilization, dormant license reclamation, spend & token burn, prompt cache efficiency, and weekly adoption)—no PromQL, LogQL, or Grafana dashboard wrangling.
4. **Single-Command Self-Hosting, Cloud-Ready Core**: Runs locally or on a \$6–\$12/mo VPS with `docker compose up`, while scoping every table by `org_id` so multi-tenant auth and billing can be layered on later without a rewrite.

---

## 2. Proposed Tech Stack

Optimized for **a solo developer**, **long-term Python maintainability**, **low hosting cost**, and **clean OTLP ingestion**:

| Layer | Choice | Why |
|---|---|---|
| **OTLP Edge & Dashboard API** | **Python 3.12+** (`uv`), **FastAPI + Uvicorn** (`METIS_RUN_MODE=edge`) | Stateless async HTTP edge handling OTLP ingestion (`POST /v1/logs`, `/v1/metrics`, `/v1/traces`), API key auth, privacy sanitization, and the Dashboard REST API (`/api/v1/*`). |
| **OTLP Decoding** | **`opentelemetry-proto`** + **`protobuf`** | Official OpenTelemetry protobuf definitions supporting both `http/protobuf` (`ParseFromString`) and `http/json` (`google.protobuf.json_format.Parse`), plus `gzip` decompression. |
| **Event Stream & DLQ** | **Redpanda (Kafka protocol)** + **`aiokafka`** + **Redpanda Console** | Single-binary C++ Kafka-compatible broker (no JVM/ZooKeeper). Provides durable buffering (`acks="all"`, idempotent producer, partitioned by `org_id`), burst smoothing during DB maintenance, and Dead-Letter Queue (`metis.otlp.dlq`) isolation. Same codebase runs locally on Redpanda or in SaaS on Redpanda Cloud / Confluent Cloud / AWS MSK. |
| **Ingest Consumer Workers** | **Dedicated Python Worker** (`python -m metis.worker_main`, `METIS_RUN_MODE=worker`) | Horizontally-scalable Kafka consumer group (`metis-ingest-workers`) draining `metis.otlp.events` in batches into PostgreSQL via `COPY`, committing offsets only after DB commit, with exponential-backoff retries and DLQ routing. |
| **Database & Driver** | **PostgreSQL 16** + **`asyncpg`** | `asyncpg`'s `copy_records_to_table` gives high-throughput batched async writes. Holds both relational data (orgs, seats, ingest keys, pricing, audit logs) and monthly range-partitioned event tables. |
| **Migrations** | **Alembic** | Standard, versioned SQL schema migrations run automatically on container startup. |
| **Frontend** | **React 19 + TypeScript + Vite** | Fast HMR in dev; compiled static bundle served directly by FastAPI (`StaticFiles`) in the same Docker container. |
| **UI & Charts** | **Tailwind CSS + Recharts + Lucide Icons** | Clean, opinionated executive dashboard components with full light/dark theme support. |
| **Packaging & IaC** | **Docker Compose (5 services)** & **Terraform (`infra/terraform/`)** | `postgres`, `redpanda`, `redpanda-console` (`:8080`), `metis` Edge (`:8000`), and `metis-worker`. Includes runnable local Docker Terraform and production AWS ECS Fargate + RDS + Redpanda Cloud Terraform environments. |
| **License** | **Apache-2.0** | Permissive enterprise-friendly open-source license with patent grant. |

### Why Not ClickHouse / Grafana?
- **vs. ClickHouse**: ClickHouse shines at 50,000+ seats, but doubles operational and RAM overhead for 120–2,000 seats. All analytics queries sit behind a clean repository interface (`AnalyticsRepository`) so the event-table backend can be swapped to ClickHouse/TimescaleDB later if hosted SaaS scale demands it.
- **Estimated Self-Hosted Cost (120-person team)**: ~1.5M–3M events/month (<600 MB/month in Postgres). Runs comfortably on a single **1–2 vCPU, 2 GB RAM VPS (~$8–$15/month)**.

---

## 3. System Architecture & Data Flow

```mermaid
flowchart LR
    subgraph DevMachines["Developer Machines (Zero Proxy)"]
        Agents["Coding Agents<br/>(Claude Code, Codex, Gemini CLI,<br/>Copilot, OpenCode, Cursor, Cline)"]
    end

    subgraph Edge["Metis Edge (FastAPI + Built React SPA)"]
        direction TB
        OTLP["OTLP/HTTP Receiver<br/>POST /v1/logs, /v1/metrics, /v1/traces<br/>(protobuf & JSON, gzip)"]
        Auth["API Key Auth &<br/>Org/Team Resolution"]
        Sanitizer["Privacy Allowlist Filter<br/>(Strips prompts, code, args in memory)"]
        Producer["RedpandaProducer (aiokafka)<br/>acks=all · gzip · key=org_id"]
        API["Dashboard REST API<br/>/api/v1/*"]
        SPA["Static React SPA<br/>(FastAPI StaticFiles)"]
    end

    subgraph Stream["Redpanda (Kafka Protocol) + Console (:8080)"]
        EventsTopic["Topic: metis.otlp.events<br/>(6 partitions, partitioned by org_id)"]
        DlqTopic["Topic: metis.otlp.dlq<br/>(2 partitions, Dead-Letter Queue)"]
        Console["Redpanda Console (:8080)<br/>Topics, Lag & DLQ Inspector"]
    end

    subgraph Worker["Metis Ingest Worker (metis-worker)"]
        Consumer["RedpandaConsumerWorker<br/>(group: metis-ingest-workers)<br/>Batching + Retries + Manual Commit"]
        Writer["Async Batch Writer<br/>(asyncpg COPY + Daily Rollups)"]
    end

    subgraph Storage["PostgreSQL 16"]
        Events["Partitioned Event Tables<br/>(api_events, tool_events, activity_metrics)"]
        Rollups["Pre-aggregated Rollups<br/>(daily_user_stats)"]
        Meta["Relational Tables<br/>(organizations, seats, ingest_keys, audit_logs)"]
    end

    Agents -- "Async OTLP/HTTP<br/>(Bearer token)" --> OTLP
    OTLP --> Auth --> Sanitizer --> Producer
    Producer -- "Kafka Binary Protocol" --> EventsTopic
    EventsTopic --> Consumer
    Consumer -- "On malformed /<br/>exhausted retries" --> DlqTopic
    Consumer --> Writer
    Writer -- "asyncpg COPY<br/>(commit offset after DB commit)" --> Events
    Writer --> Rollups
    Console -. "Admin API" .- EventsTopic
    Console -. "Admin API" .- DlqTopic
    SPA --> API
    API --> Rollups
    API --> Events
    API --> Meta
```

### Asynchronous Streaming Ingestion Pipeline
1. **Non-Blocking Receive**: `POST /v1/logs`, `POST /v1/metrics`, and `POST /v1/traces` decompress `gzip` if present and decode either `application/x-protobuf` or `application/json` using `opentelemetry-proto`.
2. **Auth & Tenant Scoping**: Validates `Authorization: Bearer mt_...` (or `X-Metis-Key`) against an in-memory TTL cache of SHA-256 hashed `ingest_keys`, resolving `org_id` (and optional `default_team`).
3. **Privacy-First Allowlist (Before Queuing)**: Only explicitly allowlisted attribute keys are extracted into typed Python dataclasses. Log `body` text, `prompt`, `assistant_response`, `tool_parameters`, and raw payloads are **dropped in memory before anything is serialized or published to Redpanda**—so raw prompts never enter the broker, DLQ, database, or logs.
4. **Durable Stream Publish (`RedpandaProducer`)**: Sanitized dataclasses are serialized to compact JSON envelopes and published over the **Kafka binary protocol** (`aiokafka`) to `metis.otlp.events` partitioned by `org_id` (`acks="all"`, idempotent, `gzip`). FastAPI returns `200 OK` only once Redpanda acknowledges the write—ensuring zero silent loss even if PostgreSQL is down for maintenance. (An `INGEST_BACKEND=memory` fallback remains available for unit tests and lightweight local dev.)
5. **Consumer Workers, Retries & DLQ (`metis-worker`)**: One or more horizontally-scaled `metis-worker` containers (`python -m metis.worker_main`, consumer group `metis-ingest-workers`) poll batches (up to `500` records or `2s`), bulk-write into PostgreSQL via `asyncpg`'s `copy_records_to_table`, auto-discover unseen users into `seats`, and upsert `daily_user_stats` in the same transaction. Offsets are committed **only after the PostgreSQL transaction succeeds**. Transient DB errors retry with exponential backoff; malformed records or exhausted batches are routed to `metis.otlp.dlq` with diagnostic headers so one bad payload never stalls a partition.
6. **Automatic Partition Management**: A `PartitionManager` runs on startup and once daily to pre-create monthly range partitions **2 months ahead** for `api_events`, `tool_events`, and `activity_metrics`, backed by `DEFAULT` partitions so month rollovers never fail, and prunes expired `ingest_event_identities` and `ingest_stream_offsets` rows.

### Replay Guarantees, Metric Temporality & DLQ Operator Runbook

- **Stream Replay Safety (`ingest_stream_offsets`)**:
  - Every Kafka/Redpanda record's `(stream_id, topic, partition_id, record_offset)` is claimed inside the **same PostgreSQL transaction** as its raw rows (`api_events`, `tool_events`, `activity_metrics`), seat discoveries, `audit_logs`, and `daily_user_stats` rollups.
  - Replaying the same Kafka offsets (for example, after a worker crash between DB commit and Kafka offset commit, or after a partition rebalance) is **exactly-once** for all event types—including logs without provider IDs and delta metric points—within the configured `STREAM_REPLAY_RETENTION_DAYS` window (default `30` days).
  - **Limits**:
    1. *Records applied before migration `0009_stream_replay_tracking`* do not have entries in `ingest_stream_offsets` (though records with 32-byte `event_id`s remain deduplicated via `ingest_event_identities`).
    2. *Exporter retries at a new Kafka offset* (e.g., an OTLP client retrying after an ambiguous publish timeout): deduplicated automatically when the exporter provides a stable source ID (OTLP span `trace_id + span_id` or log `log.record.uid`, stored in `ingest_event_identities`). Exporters that retry logs or metrics *without* a stable source ID produce a new Kafka offset and cannot be distinguished from a new event.
- **Metric Temporality**:
  - `Sum` metrics with `AGGREGATION_TEMPORALITY_DELTA` and `Gauge` metrics are accepted.
  - Unsupported `AGGREGATION_TEMPORALITY_CUMULATIVE` (or unspecified) `Sum` data points are explicitly rejected via OTLP `ExportMetricsServiceResponse.partial_success` (`rejected_data_points` + `error_message`) while valid delta/gauge points in the same mixed request are still accepted.
- **Health & Readiness Endpoints**:
  - `GET /livez`: Process liveness only (`200 OK`).
  - `GET /readyz/ingest`: Ingest edge readiness (`200 OK` when Redpanda producer is connected, independent of PostgreSQL).
  - `GET /readyz/dashboard`: Dashboard readiness (`200 OK` when PostgreSQL is reachable).
  - `GET /healthz`: Combined ALB/Docker readiness (stays `200 OK` with `status: "degraded"` during a PostgreSQL-only outage in streaming mode so warm-key OTLP ingest continues flowing).
  - Worker `GET :8001/healthz`: Exposes `worker_state` (`idle` | `catching_up` | `stalled` | `disconnected` | `unhealthy`), `oldest_unprocessed_event_age_sec`, `offset_commit_failures`, and `dlq_count`.
- **DLQ Verification & Safe Replay Runbook (`metis.otlp.dlq`)**:
  1. **Inspect** quarantined records in Redpanda Console (`:8080`) or via CLI:
     ```bash
     rpk topic consume metis.otlp.dlq -n 20 -f '%h %v\n'
     ```
     Each record carries `x-metis-error-type`, `x-metis-stream-id`, `x-metis-source-topic`, `x-metis-source-partition`, `x-metis-source-offset`, and `x-metis-payload-omitted`.
  2. **Undecodable payloads (`x-metis-payload-omitted: true`)**: Raw bytes are never written to the DLQ or logs to preserve Metis's privacy boundary; investigate using the error type and exporter configuration.
  3. **Recoverable constraint failures (`x-metis-payload-omitted: false`, e.g. missing org/FK)**: Fix the underlying condition (e.g., restore or provision the org), verify the sanitized JSON envelope matches the expected `org_id`, and republish to `metis.otlp.events` keyed by `org_id`:
     ```bash
     rpk topic produce metis.otlp.events -k "<org_id>" < verified_event.json
     ```
     Republishing writes at a new Kafka offset (so `ingest_stream_offsets` allows it to apply cleanly), while `ingest_event_identities` still prevents duplicates if the record has a 32-byte `event_id`.

---

## 4. Database Schema (PostgreSQL 16)

Every table carries `org_id` from Day 1. In single-tenant self-hosted mode, a default org is auto-seeded on first boot.

### 4.1 Relational & Multi-Tenant Tables

```sql
-- Tenants (single default row in self-hosted mode; multi-tenant in cloud SaaS)
CREATE TABLE organizations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    slug            TEXT NOT NULL UNIQUE,
    plan_tier       TEXT NOT NULL DEFAULT 'self_hosted', -- self_hosted | team | enterprise
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- API keys used in OTEL_EXPORTER_OTLP_HEADERS
CREATE TABLE ingest_keys (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id          UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    key_prefix      TEXT NOT NULL,          -- e.g. "mt_live_ab12" for UI display
    key_hash        TEXT NOT NULL UNIQUE,   -- SHA-256 hash of full token
    default_team    TEXT,                   -- optional fallback team tag
    revoked_at      TIMESTAMPTZ,
    last_used_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Licensed seat roster (enables Active vs. Dormant tracking for 120-person team)
-- Phase 1 uses raw user.email to match directly against the team roster;
-- Phase 2 adds optional HMAC-SHA256 pseudonymization.
CREATE TABLE seats (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id              UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_identifier     TEXT NOT NULL,      -- raw user.email (fallback: user.account_uuid)
    account_uuid        TEXT,               -- Claude Code user.account_uuid when present
    display_name        TEXT,
    team_name           TEXT NOT NULL DEFAULT 'Unassigned',
    is_licensed         BOOLEAN NOT NULL DEFAULT TRUE,
    monthly_seat_cost   NUMERIC(10, 2) NOT NULL DEFAULT 0,
    first_seen_at       TIMESTAMPTZ,
    last_seen_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (org_id, user_identifier)
);

-- Fallback model pricing table (USD per 1M tokens) if cost_usd is absent/0
CREATE TABLE model_pricing (
    model_pattern           TEXT PRIMARY KEY, -- SQL LIKE pattern, e.g. 'claude-sonnet-4%'
    input_per_1m            NUMERIC(10, 4) NOT NULL,
    output_per_1m           NUMERIC(10, 4) NOT NULL,
    cache_write_per_1m      NUMERIC(10, 4) NOT NULL,
    cache_read_per_1m       NUMERIC(10, 4) NOT NULL,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### 4.2 Telemetry Event Tables (Monthly Range Partitioned + `DEFAULT` Partition)

```sql
-- Derived from `claude_code.api_request` and `claude_code.api_error` log events
CREATE TABLE api_events (
    org_id                  UUID NOT NULL,
    occurred_at             TIMESTAMPTZ NOT NULL,
    session_id              TEXT NOT NULL,
    user_identifier         TEXT NOT NULL,
    team_name               TEXT NOT NULL DEFAULT 'Unassigned',
    agent_type              TEXT NOT NULL DEFAULT 'claude_code', -- future: cursor, codex, etc.
    client_surface          TEXT NOT NULL DEFAULT 'cli',         -- cli | desktop | ide | unknown
    client_version          TEXT,
    model                   TEXT NOT NULL,
    event_type              TEXT NOT NULL,  -- 'api_request' | 'api_error'
    input_tokens            BIGINT NOT NULL DEFAULT 0,
    output_tokens           BIGINT NOT NULL DEFAULT 0,
    cache_read_tokens       BIGINT NOT NULL DEFAULT 0,
    cache_creation_tokens   BIGINT NOT NULL DEFAULT 0,
    cost_usd                NUMERIC(12, 6) NOT NULL DEFAULT 0,
    duration_ms             INT NOT NULL DEFAULT 0,
    status_code             INT,            -- populated on api_error (e.g. 429, 529)
    error_type              TEXT            -- sanitized category only (e.g. rate_limit, timeout)
) PARTITION BY RANGE (occurred_at);

CREATE TABLE api_events_default PARTITION OF api_events DEFAULT;
CREATE INDEX idx_api_events_org_time ON api_events (org_id, occurred_at DESC);
CREATE INDEX idx_api_events_org_user ON api_events (org_id, user_identifier, occurred_at DESC);
CREATE INDEX idx_api_events_org_session ON api_events (org_id, session_id);

-- Derived from `claude_code.tool_result` & `claude_code.tool_decision` log events
CREATE TABLE tool_events (
    org_id              UUID NOT NULL,
    occurred_at         TIMESTAMPTZ NOT NULL,
    session_id          TEXT NOT NULL,
    user_identifier     TEXT NOT NULL,
    team_name           TEXT NOT NULL DEFAULT 'Unassigned',
    tool_name           TEXT NOT NULL,      -- e.g. 'Bash', 'Edit', 'Read', 'MCP:github'
    decision            TEXT,               -- 'accept' | 'reject' | NULL
    success             BOOLEAN,
    duration_ms         INT NOT NULL DEFAULT 0
) PARTITION BY RANGE (occurred_at);

CREATE TABLE tool_events_default PARTITION OF tool_events DEFAULT;
CREATE INDEX idx_tool_events_org_time ON tool_events (org_id, occurred_at DESC);

-- Derived from session & productivity metrics (`claude_code.session.count`,
-- `claude_code.active_time.total`, `claude_code.lines_of_code.count`,
-- `claude_code.commit.count`, `claude_code.pull_request.count`)
CREATE TABLE activity_metrics (
    org_id              UUID NOT NULL,
    occurred_at         TIMESTAMPTZ NOT NULL,
    session_id          TEXT,
    user_identifier     TEXT NOT NULL,
    team_name           TEXT NOT NULL DEFAULT 'Unassigned',
    metric_name         TEXT NOT NULL,      -- sessions | active_time_sec | loc_added | loc_removed | commits | prs
    value               DOUBLE PRECISION NOT NULL
) PARTITION BY RANGE (occurred_at);

CREATE TABLE activity_metrics_default PARTITION OF activity_metrics DEFAULT;
CREATE INDEX idx_activity_metrics_org_time ON activity_metrics (org_id, occurred_at DESC);
```

### 4.3 Pre-Aggregated Rollup Table (Fast Dashboard Queries)

```sql
-- Upserted incrementally by the background ingest worker.
-- NOTE on session_count: To guarantee zero double-counting across batches,
-- daily_user_stats.session_count is incremented ONLY by `claude_code.session.count`
-- delta metrics (never by api_events), and dashboard session queries also support
-- `COUNT(DISTINCT session_id)` from `api_events` as a fallback when metrics are disabled.
CREATE TABLE daily_user_stats (
    org_id                  UUID NOT NULL,
    day                     DATE NOT NULL,
    user_identifier         TEXT NOT NULL,
    team_name               TEXT NOT NULL DEFAULT 'Unassigned',
    model                   TEXT NOT NULL,
    client_surface          TEXT NOT NULL DEFAULT 'cli',
    request_count           INT NOT NULL DEFAULT 0,
    error_count             INT NOT NULL DEFAULT 0,
    session_count           INT NOT NULL DEFAULT 0,
    input_tokens            BIGINT NOT NULL DEFAULT 0,
    output_tokens           BIGINT NOT NULL DEFAULT 0,
    cache_read_tokens       BIGINT NOT NULL DEFAULT 0,
    cache_creation_tokens   BIGINT NOT NULL DEFAULT 0,
    cost_usd                NUMERIC(12, 6) NOT NULL DEFAULT 0,
    active_time_seconds     DOUBLE PRECISION NOT NULL DEFAULT 0,
    tool_calls              INT NOT NULL DEFAULT 0,
    PRIMARY KEY (org_id, day, user_identifier, model, client_surface)
);
```

---

## 5. Claude Code OpenTelemetry Configuration

Claude Code has native OTel support for both **Terminal CLI** and **Desktop**.

> **Important Security Behavior**: Claude Code intentionally ignores OTel variables placed inside a repository's local `.claude/settings.json` (to prevent untrusted repos from redirecting telemetry). Configuration must live in the user's shell/settings (`~/.claude/settings.json`) or an IT-deployed `managed-settings.json`.

### 5.1 Required Environment Variables

```bash
# 1. Master switch
export CLAUDE_CODE_ENABLE_TELEMETRY=1

# 2. Export metrics and structured log events over OTLP
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp

# 3. OTLP/HTTP endpoint (Metis supports both http/protobuf and http/json)
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:8000   # or https://metis.company.com

# 4. Org ingest token
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer mt_live_xxxxxxxxxxxx"

# 5. Prefer delta temporality so metric counters represent per-interval increments
export OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta

# 6. Optional: attach team/department tags without manual dashboard mapping
export OTEL_RESOURCE_ATTRIBUTES="team.name=platform,deployment.environment=prod"

# 7. Keep identity & session attribution enabled (defaults to true)
export OTEL_METRICS_INCLUDE_SESSION_ID=true
export OTEL_METRICS_INCLUDE_ACCOUNT_UUID=true

# 8. Privacy: DO NOT set these (kept off by default in Claude Code, and stripped by Metis anyway)
# OTEL_LOG_USER_PROMPTS=0
# OTEL_LOG_ASSISTANT_RESPONSES=0
# OTEL_LOG_TOOL_DETAILS=0
# OTEL_LOG_RAW_API_BODIES=0
```

*For local testing/debugging, you can optionally set `OTEL_METRIC_EXPORT_INTERVAL=10000` (10s instead of default 60s) and `OTEL_LOGS_EXPORT_INTERVAL=5000` (5s).*

### 5.2 Unified Config for Terminal CLI + Claude Code Desktop

Putting the `env` block into `~/.claude/settings.json` (per developer) or deploying `managed-settings.json` via MDM (Jamf, Kandji, Intune) applies to **both** Claude Code CLI and Claude Code Desktop:

**MDM Paths for `managed-settings.json`:**
- **macOS**: `/Library/Application Support/ClaudeCode/managed-settings.json`
- **Windows**: `C:\ProgramData\ClaudeCode\managed-settings.json`
- **Linux**: `/etc/claude-code/managed-settings.json`

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://metis.yourcompany.com",
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer mt_live_xxxxxxxxxxxx",
    "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "delta",
    "OTEL_RESOURCE_ATTRIBUTES": "team.name=engineering"
  }
}
```

### 5.3 Signal Mapping (Claude Code OTel → Metis)

To avoid double-counting between metrics and log events, Metis uses **structured log events** as the source of truth for per-request token/cost/tool/error analytics, and **metrics** for session & productivity counters:

| Claude Code Signal | Protocol | Metis Target | Fields Extracted (Allowlist Only) |
|---|---|---|---|
| `claude_code.api_request` | OTLP Logs | `api_events` + `daily_user_stats` | `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens`, `cost_usd`, `duration_ms`, `session.id`, `user.email` / `user.account_uuid`, `terminal.type` |
| `claude_code.api_error` | OTLP Logs | `api_events` + `daily_user_stats` | `model`, `status_code`, `error` (mapped to safe enum), `duration_ms`, `session.id`, user ID |
| `claude_code.tool_result` / `claude_code.tool_decision` | OTLP Logs | `tool_events` + `daily_user_stats` | `tool_name`, `decision` (`accept`/`reject`), `success`, `duration_ms`, `session.id`, user ID |
| `claude_code.user_prompt` | OTLP Logs | Seat `last_seen_at` update only | `session.id`, user ID, timestamp (**prompt text & body always dropped**) |
| `claude_code.session.count` | OTLP Metrics | `activity_metrics` + `daily_user_stats.session_count` | count, `session.id`, user ID |
| `claude_code.active_time.total` | OTLP Metrics | `activity_metrics` + `daily_user_stats.active_time_seconds` | active seconds, `session.id`, user ID |
| `claude_code.lines_of_code.count` | OTLP Metrics | `activity_metrics` | delta LOC (`type=added/removed`), user ID |
| `claude_code.commit.count` / `pull_request.count` | OTLP Metrics | `activity_metrics` | delta count, user ID |

*Session Counting Guarantee*: `daily_user_stats.session_count` is incremented **only** by `claude_code.session.count` metrics (never per-request). Dashboard queries use `GREATEST(SUM(daily_user_stats.session_count), COUNT(DISTINCT api_events.session_id))` or `COUNT(DISTINCT session_id)` on `api_events` so session counts remain accurate even if a client omits metrics or sends multiple batches per session.

---

## 6. Opinionated Dashboard Views (MVP)

Why Metis beats a DIY Grafana setup for engineering leaders:

1. **Seat Utilization (License ROI)**
   - Roster upload (CSV: `email,display_name,team_name,monthly_seat_cost`) + auto-discovery of active users.
   - Headline KPIs: **Licensed Seats**, **Active (7d / 30d)**, **Dormant Seats (0 activity in 14d/30d)**, and **Estimated Reclaimable Spend**.
   - Filterable table of active & dormant seats with one-click CSV export.
2. **Spend & Token Burn**
   - Estimated USD spend & total token burn broken down by **User**, **Team**, and **Model** (e.g., Opus vs. Sonnet vs. Haiku).
   - Stacked token breakdown (`input`, `output`, `cache_creation`, `cache_read`) + top spenders table.
3. **Cache Efficiency**
   - Organization & per-user **Cache Hit Ratio**:
     $$\text{Cache Hit Ratio} = \frac{\text{cache\_read\_tokens}}{\text{input\_tokens} + \text{cache\_creation\_tokens} + \text{cache\_read\_tokens}}$$
   - Estimated **USD Saved by Prompt Caching** (comparing actual cost vs. uncached input rate).
   - Highlights users/models with low cache hit rates.
4. **Weekly Adoption Trends**
   - Week-over-week WAU, sessions per active developer, active coding time, CLI vs. Desktop split, top tool calls + accept/reject ratios, and API error rate.

---

## 7. Deployment & Multi-Tenant Cloud Path

### Self-Hosted (`docker compose up`)
- **Services**: `metis` (Python 3.12 + Uvicorn serving UI, `/api/v1/*`, and OTLP `/v1/logs` + `/v1/metrics` on port `8000`) + `postgres:16-alpine` with a named volume.
- **Zero-config startup**: Automatically runs `alembic upgrade head`, runs `PartitionManager` (creating monthly partitions +2 months ahead), and seeds the default org and model pricing. Operators create ingest keys in the dashboard or supply an initial key through configuration.
- **Auth**: `AUTH_MODE=none` (local/VPN pilot) or `AUTH_MODE=password` (single admin login via `ADMIN_PASSWORD` env var + signed session cookie).

### Future Multi-Tenant Cloud SaaS (Clean Extension Path)
Because every query and table is already `org_id`-scoped:
- Add OIDC/SSO (WorkOS / Clerk / Auth0) mapping users to `organizations` via a `memberships` table.
- Add Stripe webhook handler updating `organizations.plan_tier` and enforcing seat/retention limits.
- Enforce PostgreSQL Row-Level Security (RLS) on `org_id` as an extra tenant-isolation guardrail.
- Scale OTLP ingestion horizontally behind a load balancer (stateless FastAPI/Uvicorn workers writing to Postgres / future ClickHouse).

---

## 8. Phased MVP Roadmap

### Phase 1: Local Pilot (120-Person Team)
*Goal: Deploy internally, onboard 120 engineers with zero workflow friction, and validate data accuracy & dashboard value.*

1. **Repo & Docker Scaffold**: Python `uv` project layout (`backend/`), Alembic migrations, Vite+React frontend (`frontend/`), multi-stage `Dockerfile`, and `docker-compose.yml`.
2. **OTLP/HTTP Ingest Engine**:
   - `POST /v1/logs` and `POST /v1/metrics` supporting `http/protobuf`, `http/json`, and `gzip`.
   - API key auth, strict privacy allowlist filter, `asyncio.Queue` + batched `asyncpg.copy_records_to_table` writer, incremental `daily_user_stats` upserter, and automatic `PartitionManager` (+2 months ahead + `DEFAULT` partitions).
   - Synthetic Claude Code OTLP load generator CLI (`metis-sim`) to simulate 120 developers locally.
3. **Core Analytics API & Seat Roster**:
   - REST endpoints for the 4 dashboard views (date-range & team filters).
   - CSV roster import (`email,display_name,team_name,monthly_seat_cost`) for mapping 120 licensed seats and tracking dormant seats.
4. **Opinionated Dashboard UI**:
   - Seat Utilization, Spend & Token Burn, Cache Efficiency, and Weekly Adoption Trends views.
   - Setup/Onboarding page with copy-paste CLI env vars and MDM `managed-settings.json`.
5. **Pilot Hardening**: Optional password auth, retention cleanup task (drops partitions older than `RETENTION_DAYS`, default 90d), and unit/integration tests.

### Phase 2: Open-Source GitHub Release
*Goal: Make Metis effortless for external engineering teams to adopt, self-host, and contribute to.*

1. **Zero-Friction Onboarding**: Interactive setup wizard, pre-built multi-arch Docker images (`ghcr.io/<org>/metis:latest`), and a `docker-compose.yml` + optional Caddy TLS template.
2. **Privacy & Security Polish**: Optional user-ID pseudonymization mode (HMAC-SHA256 with org salt), privacy audit doc proving zero prompt/code storage, and configurable model pricing UI.
3. **Community & Extensibility**:
   - Pluggable agent-adapter interface (`agent_type`) ready for Cursor, OpenAI Codex CLI, and Gemini CLI telemetry.
   - GitHub Actions CI (pytest, frontend build, Docker image publish), `LICENSE` (Apache-2.0), `CONTRIBUTING.md`, and screenshot-rich `README.md` with a live demo mode (`METIS_DEMO_MODE=true`).
4. **Alerts & Exports**: Scheduled weekly Slack/email digest (active seats, weekly spend, dormant seats) and CSV exports across all tables.
