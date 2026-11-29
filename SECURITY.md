# Security & Privacy Architecture

Metis is designed to pass internal Platform and Security reviews with minimal operational footprint.

---

## 1. Privacy-First Server-Side Allowlist

Metis operates as a **zero-proxy** OpenTelemetry (OTLP/HTTP) receiver—it never sits in the LLM request path and never handles Anthropic API keys or user credentials.

By default, Claude Code does not export prompt or code content. As defense-in-depth, Metis enforces a **strict default-deny attribute allowlist** in a single auditable module:

- **Source of truth:** [`backend/metis/ingest/allowlist.py`](backend/metis/ingest/allowlist.py)
- **Unit tests:** [`backend/tests/test_otlp_privacy.py`](backend/tests/test_otlp_privacy.py) & [`backend/tests/test_security.py`](backend/tests/test_security.py)

Even if a developer misconfigures Claude Code with `OTEL_LOG_USER_PROMPTS=1`, `OTEL_LOG_ASSISTANT_RESPONSES=1`, `OTEL_LOG_TOOL_DETAILS=1`, or `OTEL_LOG_RAW_API_BODIES=1`:
1. Raw log `body` text, `prompt`, `assistant_response`, `tool_parameters`, `raw_body`, `file_content`, and all unapproved attributes are **dropped in memory at the FastAPI edge before publishing to Redpanda**—so unapproved fields never enter `metis.otlp.events`, `metis.otlp.dlq`, PostgreSQL, or application logs.
2. Free-text error messages on API errors are mapped to a fixed safe enum (`rate_limit`, `overloaded`, `auth_error`, `timeout`, `server_error`, `network_error`, `bad_request`, `unknown`).
3. Raw OTLP JSON/protobuf payloads are never stored or forwarded to the message broker.

---

## 2. Strict Write-Only Ingest Tokens

Ingest keys (`mt_live_...`) are scoped strictly to **telemetry ingestion**:
- Stored in PostgreSQL exclusively as **SHA-256 hashes** (`ingest_keys.key_hash`); plaintext keys are displayed once at creation time.
- Valid **only** on `POST /v1/logs`, `POST /v1/metrics`, and `POST /v1/traces`.
- Explicitly **rejected with `403 Forbidden`** on every `/api/*` dashboard, read, and admin endpoint via HTTP middleware (`enforce_write_only_ingest_keys` in [`backend/metis/main.py`](backend/metis/main.py)), even when `AUTH_MODE=none`.
- Revocable immediately from the Setup UI (`DELETE /api/v1/keys/{id}`), which invalidates the in-memory key cache.

---

## 3. Ingest Abuse Protection

- **2 MB Request & Gzip-Bomb Limit:** Both raw `Content-Length`/streamed body size and decompressed `gzip` payload size are capped at `INGEST_MAX_BODY_BYTES` (default `2,097,152` bytes / 2 MB). Oversized payloads or gzip bombs are rejected with `413 Payload Too Large` before protobuf parsing.
- **Per-IP Rate Limiting:** In-memory sliding-window rate limiter on `/v1/*` (`INGEST_RATE_LIMIT_PER_MIN`, default `300 req/min/IP`), returning `429 Too Many Requests` with `Retry-After: 60`.
- **Durable Stream Buffering & Backpressure:** In streaming mode (`INGEST_BACKEND=redpanda`), sanitized events are durably buffered in Redpanda (`acks="all"`, partitioned by `org_id`) and drained at a controlled rate by `metis-worker` consumer groups, with failed/malformed records isolated to `metis.otlp.dlq`. In lightweight `memory` mode, a bounded `asyncio.Queue` (`INGEST_QUEUE_SIZE`, default `10,000`) returns `429 Too Many Requests` rather than growing memory unboundedly.

---

## 4. Container Hygiene & Health Checks

- **Non-Root Runtime:** The production container ([`Dockerfile`](Dockerfile)) runs Uvicorn/FastAPI as an unprivileged `appuser` (UID `10001`, GID `10001`, `/usr/sbin/nologin`).
- **Strictly Pinned Dependencies:** All Python dependencies are locked in [`backend/uv.lock`](backend/uv.lock) and installed with `uv sync --frozen --no-dev`.
- **Health Check:** `GET /healthz` executes a lightweight `SELECT 1` against PostgreSQL (2s timeout), returning `200 OK` when healthy or `503 Service Unavailable` when the database is unreachable—ready for AWS ALB, Kubernetes readiness/liveness probes, and Docker `HEALTHCHECK`.

---

## 5. Recommended Production Deployment

1. **TLS / HTTPS Everywhere:** Terminate TLS in front of Metis using an internal ALB, Caddy, or Nginx so `Authorization: Bearer mt_live_...` headers and telemetry metadata are encrypted in transit.
2. **Private Network / VPN:** Deploy Metis inside your corporate VPC or behind Tailscale/WireGuard/Zero-Trust proxy. Keep PostgreSQL on an internal Docker/VPC network with no public port exposure.
3. **Dashboard Access Control:** Set `AUTH_MODE=password` with a strong `ADMIN_PASSWORD` and random 32+ byte `SESSION_SECRET` (or place `/api/*` and `/` behind your corporate SSO/OAuth2 proxy such as Okta/Cloudflare Access/ALB OIDC).
4. **MDM Enforcement:** Distribute `managed-settings.json` via Jamf/Kandji/Intune so developers cannot accidentally point telemetry at an untrusted endpoint.

---

## 6. Reporting a Vulnerability

If you discover a security issue in Metis, please do not open a public GitHub issue. Report it privately to the repository maintainers with reproduction steps so we can patch and coordinate disclosure.
