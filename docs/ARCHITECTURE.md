# Metis — System Architecture & Platform Design

**Metis** is an open-source (AGPL-3.0), privacy-first by default, self-hostable analytics platform for AI coding agents across Claude Code, OpenAI Codex, Gemini CLI & Antigravity, GitHub Copilot, OpenCode, Cursor, Cline, and OpenRouter.

---

## 1. Core Design Principles

1. **Zero Proxy, Zero Friction**: Native OpenTelemetry (OTLP/HTTP) ingestion. Developers keep their existing provider accounts, credentials, and workflows—no API proxy, no MITM certs, no latency added to LLM calls.
2. **Privacy-First by Default, Opt-In Full Content Capture**: Workspaces choose between two telemetry modes during onboarding (or later in Workspace Settings):
   - **Privacy-First (Default)**: Enforces a strict server-side attribute allowlist at the HTTP ingest edge and discards raw prompts, assistant responses, code snippets, and tool arguments in memory **before** anything touches Redpanda or PostgreSQL.
   - **Full Content Capture (Opt-In)**: Extracts bounded prompt, response, and tool-argument payloads for that workspace only and isolates them on a dedicated Redpanda topic (`metis.content.captures`) and RLS-protected PostgreSQL table (`content_captures`, 1–90d retention) to unlock Prompt Intelligence (`/captures`).
3. **Opinionated Over Generic**: Built specifically for engineering leaders managing AI coding seats (seat utilization, dormant license reclamation, spend & token burn, prompt cache efficiency, and weekly adoption)—no PromQL, LogQL, or Grafana dashboard wrangling.
4. **Single-Command Self-Hosting, Cloud-Ready Core**: Runs locally or on a \$6–\$12/mo VPS with `docker compose up`, while scoping every table by `org_id` so multi-tenant auth and billing layer on cleanly without a rewrite.

---

## 2. Proposed Tech Stack

Optimized for **a solo developer**, **long-term Python maintainability**, **low hosting cost**, and **clean OTLP ingestion**:

| Layer | Choice | Why |
|---|---|---|
| **OTLP Edge & Dashboard API** | **Python 3.12+** (`uv`), **FastAPI + Uvicorn** (`METIS_RUN_MODE=edge`) | Stateless async HTTP edge handling OTLP ingestion (`POST /v1/logs`, `/v1/metrics`, `/v1/traces`), installer sync (`GET /v1/agent-config`), API key auth, workspace privacy enforcement, and the Dashboard REST API (`/api/v1/*`). |
| **OTLP Decoding** | **`opentelemetry-proto`** + **`protobuf`** | Official OpenTelemetry protobuf definitions supporting both `http/protobuf` (`ParseFromString`) and `http/json` (`google.protobuf.json_format.Parse`), plus `gzip` decompression. |
| **Event Stream & DLQ** | **Redpanda (Kafka protocol)** + **`aiokafka`** + **Redpanda Console** | Single-binary C++ Kafka-compatible broker using 4 domain-split topics (`metis.usage.events`, `metis.metrics.points`, `metis.content.captures`, `metis.ingest.dlq`), UTF-8 JSON v2 batch envelopes (`compression_type="gzip"`, `acks="all"`, keyed by `org_id`), and unified Edge + Stream DLQ metadata isolation. Same codebase runs locally on Redpanda or in SaaS on Redpanda Cloud / Confluent Cloud / AWS MSK. |
| **Ingest Consumer Workers** | **Dedicated Python Worker** (`python -m metis.worker_main`, `METIS_RUN_MODE=worker`) | Horizontally-scalable Kafka consumer group (`metis-ingest-workers`) subscribing to `metis.usage.events`, `metis.metrics.points`, and `metis.content.captures`, writing batches into PostgreSQL via `COPY`, committing offsets only after DB commit, with exponential-backoff retries and `metis.ingest.dlq` routing. |
| **Database & Driver** | **PostgreSQL 16** + **`asyncpg`** | `asyncpg`'s `copy_records_to_table` gives high-throughput batched async writes. Holds both relational data (orgs, seats, ingest keys, pricing, audit logs) and monthly range-partitioned event tables. |
| **Migrations** | **Alembic** | Standard, versioned SQL schema migrations run automatically on container startup. |
| **Frontend** | **React 19 + TypeScript + Vite** | Fast HMR in dev; compiled static bundle served directly by FastAPI (`StaticFiles`) in the same Docker container. |
| **UI & Charts** | **Tailwind CSS + Recharts + Lucide Icons** | Clean, opinionated executive dashboard components with full light/dark theme support. |
| **Packaging & IaC** | **Docker Compose (6 services)** & **Terraform (`infra/terraform/`)** | `postgres`, `redpanda`, `redpanda-console` (`:8080`), `metis` Edge (`:8000`), `metis-worker`, and `metis-db-admin` (`db-maintenance` profile). Includes runnable local Docker Terraform and production AWS ECS Fargate + RDS + Redpanda Cloud Terraform environments. |
| **License** | **AGPL-3.0** | Strong copyleft open-source license covering network and hosted SaaS use. |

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
        Auth["API Key Auth &<br/>Org / Privacy Mode Resolution"]
        Sanitizer["Privacy Policy Filter<br/>(privacy_first drops content in memory;<br/>full_capture emits isolated ContentCapture)"]
        Producer["RedpandaProducer (aiokafka)<br/>json-v2 batch · gzip · key=org_id"]
        API["Dashboard & Sync REST API<br/>/api/v1/* · /v1/agent-config"]
        SPA["Static React SPA<br/>(FastAPI StaticFiles)"]
    end

    subgraph Stream["Redpanda (Kafka Protocol) + Console (:8080)"]
        UsageTopic["Topic: metis.usage.events<br/>(API, Tool & Seat events)"]
        MetricsTopic["Topic: metis.metrics.points<br/>(High-volume metrics)"]
        ContentTopic["Topic: metis.content.captures<br/>(Opt-in full_capture only)"]
        DlqTopic["Topic: metis.ingest.dlq<br/>(Edge + Stream DLQ metadata)"]
        Console["Redpanda Console (:8080)<br/>Topics, Lag & DLQ Inspector"]
    end

    subgraph Worker["Metis Ingest Worker (metis-worker)"]
        Consumer["RedpandaConsumerWorker<br/>(group: metis-ingest-workers)<br/>Batching + Retries + Manual Commit"]
        Writer["Async Batch Writer<br/>(asyncpg COPY + Daily Rollups)"]
    end

    subgraph Storage["PostgreSQL 16"]
        Events["Partitioned Event Tables<br/>(api_events, tool_events, activity_metrics)"]
        Captures["Isolated Content Captures<br/>(content_captures, 1-90d RLS)"]
        Rollups["Pre-aggregated Rollups<br/>(daily_user_stats)"]
        Meta["Relational Tables<br/>(organizations, seats, ingest_keys, audit_logs)"]
    end

    Agents -- "Async OTLP/HTTP<br/>(Bearer token)" --> OTLP
    OTLP --> Auth --> Sanitizer --> Producer
    OTLP -- "On HTTP parse / size rejection" --> DlqTopic
    Producer -- "JSON v2 batch envelopes" --> UsageTopic
    Producer -- "JSON v2 batch envelopes" --> MetricsTopic
    Producer -- "Opt-in full_capture only" --> ContentTopic
    UsageTopic --> Consumer
    MetricsTopic --> Consumer
    ContentTopic --> Consumer
    Consumer -- "On malformed /<br/>exhausted retries" --> DlqTopic
    Consumer --> Writer
    Writer -- "asyncpg COPY<br/>(commit offset after DB commit)" --> Events
    Writer -- "Isolated insert" --> Captures
    Writer --> Rollups
    Console -. "Admin API" .- UsageTopic
    Console -. "Admin API" .- DlqTopic
    SPA --> API
    API --> Rollups
    API --> Events
    API --> Captures
    API --> Meta
```

### Asynchronous Streaming Ingestion Pipeline
1. **Non-Blocking Receive**: `POST /v1/logs`, `POST /v1/metrics`, and `POST /v1/traces` decompress `gzip` if present and decode either `application/x-protobuf` or `application/json` using `opentelemetry-proto`. Malformed encodings, corrupt gzip, or out-of-window timestamps publish metadata-only diagnostics directly to `metis.ingest.dlq` (`source="edge"`).
2. **Auth, Tenant & Privacy Resolution**: Validates `Authorization: Bearer mt_...` (or `X-Metis-Key`) against SHA-256 hashed `ingest_keys`, resolving `org_id`, optional `default_team`, and the workspace's `privacy_mode` (`privacy_first` or `full_capture`). Concurrent requests with the same key share an in-flight database lookup. Privacy-first results can be cached when the TTL is enabled. Full Capture results require a fresh lookup after the in-flight query finishes.
3. **Workspace Privacy Enforcement (Before Queuing)**:
   - In **`privacy_first` mode (default)**, only explicitly allowlisted metadata attributes are extracted. Log `body` text, `prompt`, `assistant_response`, `tool_parameters`, and raw payloads are **dropped in memory before anything is serialized or published to Redpanda**—so raw prompts never enter the broker, DLQ, database, or logs.
   - In **`full_capture` mode (opt-in)**, the edge reads the current capture policy, redacts recognized credentials before truncation, and routes content exclusively to `metis.content.captures` → `content_captures`. Capture hygiene counts use a boolean recorded at ingestion across all captured fields. For older rows, the report counts existing redaction markers and checks a bounded sample of unmarked historical prompts. The worker checks the capture generation while holding a share lock on the workspace policy. A change of privacy mode invalidates older queued captures. Broker retention also applies to content requests already acknowledged under an earlier policy.
4. **Durable Domain-Split Stream Publish**. The edge groups items by `(topic, org_id)` into UTF-8 JSON v2 batch envelopes (`gzip` compressed at the Kafka batch layer) across `metis.usage.events`, `metis.metrics.points`, and (only when `full_capture` is enabled) `metis.content.captures`. Shared deployments use authenticated TLS and sign envelopes so workers can verify the record and its workspace key. Local development can also use a bounded in-memory queue.
5. **Consumer workers and retries**. Workers verify and decode broker batches, bulk-write usage events, metrics, and isolated content captures, and update seats and rollups in one PostgreSQL transaction. They commit offsets after database writes succeed. Dead-letter records preserve failure metadata and source coordinates (`metis.ingest.dlq`).
6. **Partition & Content Retention Management**. Monthly partitions are normally created two months ahead. Local mode runs maintenance at startup and daily. Shared mode schedules a separate database administration job for partition maintenance, retention expiry, and per-workspace `content_captures` pruning (`content_retention_days`, 1–90 days).

### Replay Guarantees, Metric Temporality & DLQ Operator Runbook

- **Stream Replay Safety (`ingest_stream_offsets`)**:
  - Every Kafka/Redpanda record's `(stream_id, topic, partition_id, record_offset)` is claimed inside the **same PostgreSQL transaction** as its raw rows (`api_events`, `tool_events`, `activity_metrics`), seat discoveries, `audit_logs`, and `daily_user_stats` rollups.
  - A worker binds each stream and topic name to the broker cluster and topic IDs before consuming. It verifies those IDs again before processing nonempty polls. A new topic name gets an independent ledger. Reusing the same topic name on a replacement broker requires a new stream ID and consumer group.
  - Replaying the same Kafka offsets (for example, after a worker crash between DB commit and Kafka offset commit, or after a partition rebalance) is **exactly-once** for all event types—including logs without provider IDs and delta metric points—within the configured `STREAM_REPLAY_RETENTION_DAYS` window (default `30` days).
  - **Limits**:
    1. *Records applied before migration `0009_stream_replay_tracking`* do not have entries in `ingest_stream_offsets` (though records with 32-byte `event_id`s remain deduplicated via `ingest_event_identities`).
    2. *Exporter retries at a new Kafka offset* (e.g., after an ambiguous publish timeout): Metis deduplicates stable span or log IDs. For supported logs and scalar metrics with a client timestamp, it hashes approved metadata and exporter resource and scope, then tracks repeated occurrences within the same export. A retry of the same export deduplicates even if records are reordered. A separately batched retry or an export sent across the fallback identity upgrade can receive new IDs. Two independent exports with identical approved metadata and no provider ID can still be indistinguishable.
- **Metric Temporality**:
  - `Sum` metrics with `AGGREGATION_TEMPORALITY_DELTA` and `Gauge` metrics are accepted.
  - Unsupported `AGGREGATION_TEMPORALITY_CUMULATIVE` (or unspecified) `Sum` data points are explicitly rejected via OTLP `ExportMetricsServiceResponse.partial_success` (`rejected_data_points` + `error_message`) while valid delta/gauge points in the same mixed request are still accepted.
- **Health & Readiness Endpoints**:
  - `GET /livez`: Process liveness only (`200 OK`).
  - `GET /readyz/ingest`: Ingest transport and PostgreSQL readiness for database-backed key lookups. In streaming deployments, `/healthz` can stay up in a degraded state while warm privacy-first keys continue working.
  - `GET /readyz/dashboard`: Dashboard readiness (`200 OK` when PostgreSQL is reachable).
  - `GET /healthz`: Combined local dependency health. AWS uses `/livez` for task replacement and collects the dependency checks separately.
  - Worker `GET :8001/healthz` listens on loopback and reports consumer status. Its optional `/metrics` reports lag from committed offsets and estimates the time to drain each shrinking backlog.
- **DLQ Verification & Safe Replay Runbook (`metis.ingest.dlq`)**:
  1. **Inspect** quarantined records in Redpanda Console (`:8080`) or via CLI:
     ```bash
     rpk topic consume metis.ingest.dlq -n 20 -f '%h %v\n'
     ```
     Each record carries `x-metis-error-type`, `x-metis-dlq-source` (`edge` or `stream`), `x-metis-stream-id`, `x-metis-source-topic`, `x-metis-source-partition`, `x-metis-source-offset`, and `x-metis-payload-omitted`.
  2. Use the error type and source coordinates to investigate. Dead-letter records omit the telemetry payload.
  3. After correcting the cause, use the authorized exporter or a controlled replay from the retained source topic to preserve the workspace, signature, and deduplication rules.

---

## 4. Database Schema (PostgreSQL 16)

Every table carries `org_id` from Day 1. In single-tenant self-hosted mode, a default org is auto-seeded on first boot.

### 4.1 Relational & Multi-Tenant Tables

```sql
-- Tenants (single default row in self-hosted mode; multi-tenant in cloud SaaS)
CREATE TABLE organizations (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                    TEXT NOT NULL,
    slug                    TEXT NOT NULL UNIQUE,
    plan_tier               TEXT NOT NULL DEFAULT 'self_hosted', -- self_hosted | team | enterprise
    privacy_mode            TEXT NOT NULL DEFAULT 'privacy_first', -- privacy_first | full_capture
    content_retention_days  INT NOT NULL DEFAULT 14,               -- 1..90 days for content_captures
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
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

# 8. Privacy: managed automatically via install-metis.sh (/v1/agent-config sync)
# - Privacy-First workspaces omit OTEL_LOG_USER_PROMPTS
# - Full Content Capture workspaces set OTEL_LOG_USER_PROMPTS=1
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
| `claude_code.user_prompt` | OTLP Logs | Seat `last_seen_at` (plus `content_captures` in `full_capture` mode) | `session.id`, user ID, timestamp (`prompt` captured only when workspace `privacy_mode = 'full_capture'`; dropped in memory in `privacy_first`) |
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

### Self-hosted

Local Compose publishes the dashboard and OTLP receiver on loopback and provisions local dependencies. Shared deployments require HTTPS and dashboard authentication. The dashboard uses expiring and revocable PostgreSQL sessions with administrator and optional viewer roles. Shared database migration and maintenance jobs use credentials separate from the runtime services. See [Security and deployment](./SECURITY.md).

### Multi-Tenant Cloud SaaS (Implemented Core & Future Extensions)

Every query and table is `org_id`-scoped, with core multi-tenant SaaS capabilities already implemented:
- **OIDC/SSO & Workspaces (Implemented)**: Standards-compliant OIDC authentication (`AUTH_MODE=oidc` or `hybrid`) with PKCE (`S256`), mapping verified `users` to `organizations` via `org_memberships` (`owner`/`admin`/`viewer`) and `workspace_invitations`.
- **Stripe Billing (Implemented)**: Optional `BILLING_ENABLED=true` integration (`backend/metis/cloud/billing.py`) providing Checkout, Customer Portal, HMAC-verified `/api/v1/billing/webhook` handling, `org_subscriptions`, and transactional `seat_limit` enforcement.
- **PostgreSQL Row-Level Security (Implemented)**: `FORCE ROW LEVEL SECURITY` policies (`metis.tenant_id` / `metis.control_plane`) enforced across tenant-scoped, content-capture, and platform telemetry tables under least-privilege runtime database roles.
- **Future External Extensions**: High-volume ClickHouse/TimescaleDB event-store offloading behind `AnalyticsRepository`, enterprise SAML/SCIM directory sync, and multi-region active-active replication.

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
   - GitHub Actions CI (pytest, frontend build, Docker image publish), `LICENSE` (AGPL-3.0), `CONTRIBUTING.md`, and screenshot-rich `README.md` with a live demo mode (`METIS_DEMO_MODE=true`).
4. **Alerts & Exports**: Scheduled weekly Slack/email digest (active seats, weekly spend, dormant seats) and CSV exports across all tables.
