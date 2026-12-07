# Metis

**Open-source, self-hostable analytics for AI coding agents.** Track adoption, cost, and reliability across Claude Code, OpenAI Codex, Gemini CLI & Antigravity, GitHub Copilot, OpenCode, Cursor, Cline, and OpenRouter.

- **Zero Proxy**: Native OpenTelemetry (OTLP/HTTP) receiver (`http/protobuf`, `http/json`, `gzip`) across every supported coding agent.
- **Workspace-controlled content capture.** By default, the receiver drops prompts, responses, code snippets, and tool arguments before telemetry reaches Redpanda or PostgreSQL. Workspace admins can enable capture during onboarding or in Settings. Content sent by supported agents is kept in the isolated `metis.content.captures` stream and `content_captures` table for prompt analytics, with 1–90 days of configurable database retention.
- **Unified Workspace Installer**: `install-metis.sh` syncs with `GET /v1/agent-config` using one ingest key to configure every active local agent with the workspace's privacy mode, prune disabled agents, and remove all local Metis config with `--uninstall`.
- **Resilient Domain-Split Streaming Ingest**: Stateless FastAPI OTLP Edge publishes UTF-8 JSON v2 batch envelopes (`gzip`-compressed on the wire) to 4 **Redpanda** topics (`metis.usage.events`, `metis.metrics.points`, `metis.content.captures`, `metis.ingest.dlq`), processed by dedicated consumer workers (`metis-worker`) with exponential-backoff retries, manual offset commits, and unified Edge + Stream DLQ metadata.
- **Insights**: Seat Utilization with developer profiles, Spend, Cache Efficiency, Adoption, Productivity & MCP, Reasoning Tokens, Model Right-Sizing, Latency Percentiles, and Client Version Drift.
- **Local and shared deployment**: `docker compose up` for loopback development, a shared HTTPS overlay, and local Docker and AWS ECS Fargate configurations under [infra/terraform/](./infra/terraform/README.md).

---

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
```

On first boot, Metis runs migrations, maintains partitions, creates the Redpanda topics, and seeds the default organization. Create an ingest key under **API Keys**. New keys expire after 90 days by default. The first display is the only time the dashboard shows the credential.

- The dashboard and OTLP edge listen at **http://localhost:8000**.
- Enable the optional local Redpanda Console with `docker compose --profile diagnostics up -d redpanda-console`.

For an existing installation, review the database retention rules and supported Redpanda upgrade path before recreating services. Follow [Security and deployment](./docs/SECURITY.md) for shared access, legacy key rotation, and maintenance.

### Try the API in Bruno or Postman

Open the [Metis API collections](./api/collections/README.md) for ready-to-run requests covering health, authentication, dashboard reads, workspace changes, and telemetry ingestion.

### Deploy with Terraform
See [infra/terraform/README.md](./infra/terraform/README.md) for both the local Docker Terraform environment (`infra/terraform/environments/local`) and the production AWS SaaS environment (`infra/terraform/environments/aws-saas`).

### Demo workspace

Set `METIS_DEMO_MODE=true` and start Metis. Choose **Acme Corp (Demo)** under **Workspace** in the sidebar to explore the synthetic 120-seat sample. The workspace has its own PostgreSQL organization ID and is read-only in the dashboard. Metis rejects ingest keys belonging to the demo organization. Seeding code lives in `backend/metis/demo.py` and is loaded on startup only when demo mode is enabled.

To remove it from your workspace list in the current browser, open **Demo Settings** and choose **Remove Demo**. You can restore it from **Profile**.

To disable it for the entire installation, set `METIS_DEMO_MODE=false` and recreate the web container to hide the workspace and stop seeding it. This leaves its existing rows available for a later re-enable. To permanently remove the sample after disabling the feature, delete the organization with both `slug = 'demo'` and `plan_tier = 'demo'` in PostgreSQL. Its telemetry and related records follow PostgreSQL’s foreign-key cascades.

### Load-test a disposable workspace

The `metis-sim` command sends synthetic telemetry through the receiver to the workspace owning the supplied ingest key. Use it against a disposable development instance.

```bash
cd backend
uv run metis-sim --endpoint http://localhost:8000 --key <YOUR_MT_LIVE_KEY> --seats 120 --days 30
```

---

## Local Development

```bash
# 1. Start a disposable development PostgreSQL instance
docker run --rm -d --name metis-dev-postgres -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=metis -e POSTGRES_PASSWORD=metis -e POSTGRES_DB=metis postgres:16-alpine

# 2. Run FastAPI backend
cd backend
uv sync --extra dev
INGEST_BACKEND=memory uv run uvicorn metis.main:app --reload --port 8000 --no-proxy-headers --no-access-log

# 3. Run React frontend (in another terminal)
cd frontend
npm ci
npm run dev
```

## Reporting conventions

The workspace time zone applies to displayed timestamps, report date filters, calendar buckets, and CSV exports. Relative ranges include the current workspace day, and custom ranges include both dates. Adoption can be grouped by day, week, or month. Week starts are configurable. Metis stores event timestamps in UTC. Historical aggregates without retained event timestamps keep their original stored date.

Costs are stored and exported in USD. Automatic display uses AUD for Australian timezones, with an optional USD override. AUD amounts are indicative conversions using the quoted date’s [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) throughout the selected report. USD totals include provider-reported amounts, model-catalog estimates, and known historical amounts. Requests with unavailable pricing are counted separately. Older telemetry may have a known amount without a recorded pricing source. Retries are deduplicated for spans with valid trace and span IDs and for logs with a stable `log.record.uid`.

Use the download icon in the report header to open **Application Settings → Data Exports** with the current workspace and filters selected. Pick more reports to download their CSV files in the same ZIP. Administrators can include Prompt Captures metadata. Captured text and tool arguments stay in the Prompt Captures view.

**Overview → All Insights** lists findings with links to the source reports. Select several findings to mark them done together or recover them under **Show reviewed**.

**Health → Telemetry Coverage** shows reporting agents first and scopes coverage to the selected dates. **Last Seen** reflects retained history. Open **Receiver Diagnostics** for observed signals and **Metric Reference** for metric names the receiver understands. **Health → System Health** shows receiver and pipeline diagnostics to administrators within their access scope. Provider details break down request counts by client surface and token usage. Spend, Reliability, MCP, and Productivity show exporter measurements alongside request and tool event reports.

Codex setup enables a trace timing exporter alongside logs and metrics. OpenCode setup collects log events (enabling `capturePromptInLogs` only when the workspace uses Full Content Capture) and flushes aggregate metrics every 15 seconds. For VS Code's separate [Copilot Agent Host exporter](https://code.visualstudio.com/docs/agents/guides/monitoring-agents#configure-dynamic-headers), configure the Metis endpoint and an ingest authorization header through the managed headers provider; client content capture follows the workspace's privacy mode (`captureContent` in VS Code / `logPrompts` in Gemini CLI / `OTEL_LOG_USER_PROMPTS` in Claude Code).

Select rows in **Developer Spend** or the **Developer Roster** and choose **Edit selected** to update their team or USD monthly seat fee. Bulk edits apply to seats in the active workspace and are recorded in **Changes**.

Run `npm test` from `frontend` for browser-client and reporting regression tests. Set `METIS_TEST_DATABASE_URL` to a disposable PostgreSQL instance and run `python -m pytest` in `backend` to include migration, database-role, and ingestion tests.

### Import provider and delivery reports

Workspace administrators can upload a JSON array in **Application Settings → Import Provider & Delivery Reports**. The endpoint is `POST /api/v1/report-import/{dataset}` with `billing`, `adoption`, or `delivery` as the dataset. Files are limited to 2,000 rows and 1 MiB. Each import reports how many rows changed, and repeating the same file has no effect.

| Dataset | Record fields and reporting grain |
| --- | --- |
| Billing | One daily value per `day`, `source`, `measure`, `unit`, and optional `team_name`. Supply `amount` in the original currency, credits, or `aiu`. Use `billed` or `estimated` for currency and `consumed` for usage units. |
| Adoption | One daily value per `day`, `source`, `measure`, and optional `team_name`. Supply the integer `amount` reported by the provider. |
| Delivery | One snapshot per `kind` and stable `reference`. Supply `occurred_at` with an explicit offset, plus PR milestones and first CI outcome or production deployment milestones. Supply `agent_type` only when explicitly attributed. Metis hashes the reference before persistence. |

The UI includes a sample for each dataset. Aggregate provider exports to the documented grain before uploading. Reimport a complete row to update it. Leave `team_name` empty for a workspace-wide record. Billing sources and units remain individually visible alongside telemetry in Spend. Daily provider adoption appears in Adoption, and imported PR and deployment outcomes appear in Productivity. Use PR metadata, timestamps, counts, and outcomes for delivery imports.

## Upgrading & Backups

Back up PostgreSQL before upgrading Metis or changing retention settings. Store backups in a private directory outside the checkout.

```bash
# Create a private logical backup from a local Compose deployment
umask 077
backup_dir="$HOME/.local/share/metis/backups"
mkdir -p "$backup_dir"
docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-metis}" "${POSTGRES_DB:-metis}" \
  > "$backup_dir/metis-$(date -u +%Y%m%dT%H%M%SZ).sql"

# Check out the release so Compose and migrations match the application
git fetch --tags
git checkout "$METIS_RELEASE_TAG"  # Set this to the tag of the release you are installing.

# Rebuild the API and worker from that exact source checkout
docker compose up -d --build --wait
```

To use a published image, set `METIS_IMAGE` in `.env` to the exact GHCR image reference from the GitHub Release. Run `docker compose pull metis metis-worker` and then `docker compose up -d --no-build --wait` from the matching checkout.

In shared deployments (`DEPLOYMENT_MODE=shared`), run schema migrations first with `python -m metis.db_admin migrate` before rolling the edge and worker containers. See [docs/SECURITY.md](./docs/SECURITY.md) and [infra/terraform/README.md](./infra/terraform/README.md) for Redpanda upgrade steps and daily maintenance scheduling.

Schedule a brief maintenance window for shared deployments upgrading through migration `0015`. Pause the edge before applying the migration and start the new edge once it completes so requests use the new database tenant scope. Keep the database backup for recovery.

## Documentation

- [Architecture and ingestion pipeline](./docs/ARCHITECTURE.md)
- [Deployment security and operations](./docs/SECURITY.md)
- [Bruno and Postman API collections](./api/collections/README.md)
- [Release history](./CHANGELOG.md)

## Contributing & Support

- See [CONTRIBUTING.md](./CONTRIBUTING.md) for local setup, testing, and pull-request guidelines.
- Report bugs or request features via GitHub Issues (never include raw ingest keys, passwords, or private telemetry).
- Report vulnerabilities through the [security policy](./SECURITY.md).

## License

Metis is licensed under [AGPL-3.0-only](./LICENSE). Official images link to their exact source revision in the dashboard and list the source repository and commit in their OCI labels. Bundled dashboard dependency notices are available at `/assets/third-party-licenses.md`. Compose pulls the separately licensed Redpanda image from its upstream registry.
