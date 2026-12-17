# Metis Telemetry Collectors & Delivery Resilience

Metis supports three OTLP collection topologies so teams can trade off zero-footprint setup against durable offline buffering and fleet-wide health visibility.

## Deployment Modes

| Mode | Topology | Buffering | Best For |
| --- | --- | --- | --- |
| **Direct** | Coding agents -> Metis `/v1/{logs,metrics,traces}` | Agent in-memory retry only | Fast local evaluation or always-connected workstations |
| **Local Collector** | Coding agents -> `http://127.0.0.1:4318` -> Metis server | Encrypted local disk spool with automatic backfill | Developer laptops, VPN/tunnel drops, offline sessions |
| **Enterprise Gateway** | Coding agents -> Shared OTel Collector Gateway -> Metis server | Native encrypted queue behind a mutual TLS receiver | Managed networks, centralized egress control, MDM fleets |

When one or more collectors register via `POST /v1/collectors/heartbeat`, the **Integrations** overview (`/api/v1/providers/overview`) includes a `collector_health` summary showing fleet health (`healthy`, `degraded`, `offline`), pending queue depth, dropped/rejected counts, and an overall `completeness_status` (`direct_only`, `complete`, `backfilling`, `degraded`, or `data_loss`).

---

## Configuration Defaults

### Collector & Health Thresholds

- **Local listener**: `127.0.0.1:4318` (loopback-only; configurable via `--collector-port` / `-Port` in `1024..65535`).
- **Default buffer capacity**: `512 MiB` (`536,870,912` bytes) per collector, `7`-day retention (`1..90` days), configurable eviction policy (`drop_oldest` or `reject_new`).
- **Heartbeat cadence**: `60` seconds (`recommended_heartbeat_interval_sec`).
- **Offline threshold**: `COLLECTOR_OFFLINE_THRESHOLD_MINUTES=10` (range `1..1440`). Any collector whose `last_heartbeat_at` exceeds this threshold transitions to `effective_status: "offline"` with `heartbeat_stale: true`.

### Server Replay Admission & Live Traffic Priority

When offline collectors reconnect and flush backlogged batches, they tag backfill traffic with `X-Metis-Traffic-Class: replay`. The Metis ingest router protects live telemetry from backfill spikes using:

| Setting | Default | Description |
| --- | --- | --- |
| `INGEST_ORG_RATE_LIMIT_PER_MIN` | `3000` | Sliding-window per-workspace OTLP request limit |
| `INGEST_ORG_REPLAY_RATE_LIMIT_PER_MIN` | `1200` | Sliding-window per-workspace limit for `X-Metis-Traffic-Class: replay` requests |
| `INGEST_MAX_CONCURRENT_REQUESTS` | `16` | Maximum concurrent in-flight OTLP requests per edge worker |
| `INGEST_REPLAY_CONCURRENCY_RESERVE` | `4` | Concurrency slots always reserved for live requests; replay traffic receives HTTP `429` (`Retry-After: 5`) when `available_slots <= reserve` |

---

## Encryption & Privacy Guarantees

- **Zero raw secrets stored or logged**: Metis never persists raw ingest keys in `collectors` or `audit_logs`. Only the masked `key_prefix` is recorded during collector registration.
- **Loopback-only local binding**: Local collector installs point agents to `http://127.0.0.1:<port>` (never binding non-loopback interfaces unless explicitly configured in an enterprise gateway).
- **Privacy-First by default**: Both collector modes always filter payloads in memory before writing encrypted batches. Full Content Capture requires direct delivery.
- **Tenant & RLS isolation**: The `collectors` table enforces PostgreSQL Row-Level Security (`metis_tenant_isolation`) scoped by `org_id`.

---

## `metis collector` CLI & Installers

### Installing the `metis` CLI

Install the lightweight `metis` CLI cleanly on any developer laptop (macOS, Linux, or Windows) via `uv`:

```sh
uv tool install "git+https://github.com/ay-mich/metis.git#subdirectory=backend"
```

Or from a local checkout:

```sh
uv tool install ./backend
```

### `metis collector` Commands

- `metis collector init --upstream-url <https://metis.example.com> --listen-port 4318`: Initializes local collector configuration and private spool directory (reads `METIS_KEY` from the environment or hidden prompt; supports `--use-os-keyring` and `--developer-identifier`).
- `metis collector run` / `status` / `pause` / `resume` / `flush` / `diagnostics`: Runs the collector daemon in the foreground, inspects queue depth/connectivity, pauses/resumes forwarding (with `--update-key` for key rotation), flushes buffered batches, or prints diagnostics.
- `metis collector install-service` / `uninstall-service`: Registers or removes the OS user service (launchd on macOS, systemd user unit on Linux, Task Scheduler on Windows).

### Automated Installers

- **macOS / Linux (`GET /setup/install.sh`)**:
  ```sh
  curl -fsSL https://metis.example.com/setup/install.sh -o install-metis.sh
  METIS_KEY="mt_live_..." bash install-metis.sh --collector --collector-port 4318
  ```
  - Syncs enabled agents and `privacy_mode` from `$METIS_UPSTREAM_URL/v1/agent-config`.
  - Configures all enabled coding agents to export to `http://127.0.0.1:4318`.
  - Requires the Metis CLI on `PATH`. The installer checks the authenticated service status before changing agent files.
  - Pass `--collector --uninstall` to remove agent configurations and uninstall the collector service.

- **Windows PowerShell (`GET /setup/install-collector.ps1`)**:
  ```powershell
  $env:METIS_KEY = "mt_live_..."
  .\install-metis-collector.ps1 -Endpoint "https://metis.example.com" -Port 4318
  ```
  - Syncs workspace agent selections from `/v1/agent-config`, configures local Windows agents to emit to `http://127.0.0.1:4318`, and invokes `metis collector init` + `install-service` (or `uninstall-service` with `-Uninstall`).

### Enterprise Gateway

Use one gateway per workspace. Run the native collector outside the Metis server lifecycle. Supply the workspace credential via `METIS_KEY` during initialization.

```sh
metis collector init --mode gateway --listen-port 14318 --upstream-url https://metis.example.com
metis collector install-service
```

Run [the OTel receiver](../infra/otel-collector/enterprise-gateway.yaml) on the same host and network namespace. Mount the receiver certificate, private key and dedicated client CA under `/etc/otelcol/tls` at the paths in the YAML. Provide the same workspace key as `METIS_INGEST_KEY` to the receiver through a secret manager. Require workstation client certificates issued by that CA. Keep port 14318 private. The receiver sends synchronously to the authenticated native collector on loopback. If it is unavailable, senders must retry. The receiver has no raw disk spool.

### Recovery and rotation

- Reinstallations retain collector identity. Each queue is bound to its upstream and credential. A mismatch or nonempty legacy queue without a binding stops startup and preserves the data. Restore the original installation and drain the queue before upgrading. Use a separate data directory for another workspace.
- Rotate credentials with `metis collector resume --update-key` on a running collector. The replacement must resolve to the workspace verified through an earlier heartbeat or the original credential. Rotate before revoking the old key. Update the gateway receiver credential at the same time.
- On restart, previous batches are replay traffic. Throttling increases the replay interval while allowing live exports to proceed. The server reserves a quarter of each shared rate budget for live requests when capacity permits. Limits apply per edge process.
- The dashboard counts drops when first reported by a heartbeat, which can be later than the missing events. The period follows the report dates or defaults to 24 hours. Current queue depth and delivery state remain live. Removing a collector also removes its reported loss history.
