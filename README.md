# Metis

**Open-source, privacy-first, self-hostable analytics dashboard for AI coding agents** — starting with **Claude Code** (Terminal CLI & Desktop) on Team/Enterprise plans.

- **Zero Proxy**: Native OpenTelemetry (OTLP/HTTP) receiver (`http/protobuf`, `http/json`, `gzip`) across Claude Code, OpenAI Codex, Gemini CLI, GitHub Copilot, OpenCode, Cursor, Cline, and OpenRouter.
- **Privacy-First**: Strict server-side attribute allowlist strips raw prompts, assistant responses, code, and tool arguments in memory **before** anything is published to Redpanda or persisted to PostgreSQL.
- **Resilient Streaming Ingest**: Stateless FastAPI OTLP Edge publishes sanitized batches to **Redpanda** (Kafka protocol, partitioned by `org_id`) with dedicated consumer workers (`metis-worker`), exponential-backoff retries, manual offset commits, and a Dead-Letter Queue (`metis.otlp.dlq`).
- **Insights**: Seat Utilization with developer profiles, Spend, Cache Efficiency, Adoption, Productivity & MCP, Reasoning Tokens, Model Right-Sizing, Latency Percentiles, and Client Version Drift.
- **Local and shared deployment**: `docker compose up` for loopback development, a shared HTTPS overlay, and local Docker and AWS ECS Fargate configurations under [infra/terraform/](./infra/terraform/README.md).

See [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) for the full system design and streaming data flow, [docs/SECURITY.md](./docs/SECURITY.md) for privacy & security guarantees, and [CHANGELOG.md](./CHANGELOG.md) for release history.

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

### Simulate a 120-Person Team Locally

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

Daily and weekly reports use UTC calendar dates. Relative ranges include the current UTC day. Custom ranges include both dates. The workspace time zone controls displayed event timestamps and the hourly activity heatmap. Adoption can be grouped by UTC day, week, or calendar month. Week starts are configurable.

Costs are stored and exported in USD. Automatic display uses AUD for Australian timezones, with an optional USD override. AUD amounts are indicative conversions using the quoted date’s [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) throughout the selected report. USD totals include provider-reported amounts, model-catalog estimates, and known historical amounts. Requests with unavailable pricing are counted separately. Older telemetry may have a known amount without a recorded pricing source. Retries are deduplicated for spans with valid trace and span IDs and for logs with a stable `log.record.uid`.

Use **Export data** on a report to open **Application Settings → Data Exports** with the current workspace and filters selected. Pick more reports to download their CSV files in the same ZIP.

Select rows in **Developer Spend** or the **Developer Roster** and choose **Edit selected** to update their team or USD monthly seat fee. Bulk edits apply to seats in the active workspace and are recorded in **Changes**.

Run `npm test` from `frontend` for browser-client and reporting regression tests. Set `METIS_TEST_DATABASE_URL` to a disposable PostgreSQL instance and run `python -m pytest` in `backend` to include migration, database-role, and ingestion tests.

## Upgrading & Backups

Back up PostgreSQL before upgrading Metis or changing retention settings:

```bash
# Create a logical backup from a local Compose deployment
docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-metis}" "${POSTGRES_DB:-metis}" > metis-backup.sql

# Check out the release so Compose and migrations match the application
git fetch --tags
git checkout v0.5.0

# Rebuild the API and worker from that exact source checkout
docker compose up -d --build --wait
```

To use a published image, set `METIS_IMAGE` in `.env` to the exact GHCR image reference from the GitHub Release. Run `docker compose pull metis metis-worker` and then `docker compose up -d --no-build --wait` from the matching checkout.

In shared deployments (`DEPLOYMENT_MODE=shared`), run schema migrations first with `python -m metis.db_admin migrate` before rolling the edge and worker containers. See [docs/SECURITY.md](./docs/SECURITY.md) and [infra/terraform/README.md](./infra/terraform/README.md) for Redpanda upgrade steps and daily maintenance scheduling.

Schedule a brief maintenance window for shared deployments upgrading through migration `0015`. Pause the edge before applying the migration and start the new edge once it completes so requests use the new database tenant scope. Keep the database backup for recovery.

## Contributing & Support

- See [CONTRIBUTING.md](./CONTRIBUTING.md) for local setup, testing, and pull-request guidelines.
- Report bugs or request features via GitHub Issues (never include raw ingest keys, passwords, or private telemetry).
- Report security vulnerabilities privately following [docs/SECURITY.md](./docs/SECURITY.md).

## License

Apache-2.0 — see [LICENSE](./LICENSE).
