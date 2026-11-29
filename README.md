# Metis

**Open-source, privacy-first, self-hostable analytics dashboard for AI coding agents** — starting with **Claude Code** (Terminal CLI & Desktop) on Team/Enterprise plans.

- **Zero Proxy**: Native OpenTelemetry (OTLP/HTTP) receiver (`http/protobuf`, `http/json`, `gzip`) across Claude Code, OpenAI Codex, Gemini CLI, GitHub Copilot, OpenCode, Cursor, Cline, and OpenRouter.
- **Privacy-First**: Strict server-side attribute allowlist strips raw prompts, assistant responses, code, and tool arguments in memory **before** anything is published to Redpanda or persisted to PostgreSQL.
- **Resilient Streaming Ingest**: Stateless FastAPI OTLP Edge publishes sanitized batches to **Redpanda** (Kafka protocol, partitioned by `org_id`) with dedicated consumer workers (`metis-worker`), exponential-backoff retries, manual offset commits, and a Dead-Letter Queue (`metis.otlp.dlq`).
- **Insights**: Seat Utilization with developer profiles, Spend, Cache Efficiency, Adoption, Productivity & MCP, Reasoning Tokens, Model Right-Sizing, Latency Percentiles, and Client Version Drift.
- **Single-Command Deploy & Terraform IaC**: 5-service `docker compose up` (`postgres`, `redpanda`, `redpanda-console`, `metis`, `metis-worker`) plus local Docker and AWS ECS Fargate SaaS Terraform stacks under [infra/terraform/](./infra/terraform/README.md).

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the full system design and streaming data flow, [SECURITY.md](./SECURITY.md) for privacy & security guarantees, and [CHANGELOG.md](./CHANGELOG.md) for release history.

---

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up -d --build
```

On first boot, Metis runs Alembic migrations, creates monthly PostgreSQL partitions (+2 months ahead + `DEFAULT` partitions), creates the Redpanda topics (`metis.otlp.events` and `metis.otlp.dlq`), and seeds your default organization. Create an ingest key in the dashboard under **API Keys**, or supply your own through `INITIAL_INGEST_KEY` before startup.

- **Metis Dashboard & OTLP Edge**: **http://localhost:8000**
- **Redpanda Console (Topics, Lag & DLQ)**: **http://localhost:8080**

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
# 1. Start PostgreSQL
docker compose up -d postgres

# 2. Run FastAPI backend
cd backend
uv sync --extra dev
uv run uvicorn metis.main:app --reload --port 8000

# 3. Run React frontend (in another terminal)
cd frontend
npm install
npm run dev
```

## Reporting conventions

Daily and weekly reports use UTC calendar dates. Relative ranges include the current UTC day. Custom ranges include both dates. The workspace time zone controls displayed event timestamps and the hourly activity heatmap. Adoption can be grouped by UTC day, week, or calendar month. Week starts are configurable.

Costs are stored and exported in USD. Automatic display uses AUD for Australian timezones, with an optional USD override. AUD amounts are indicative conversions using the quoted date’s [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) throughout the selected report. USD totals include provider-reported amounts, model-catalog estimates, and known historical amounts. Requests with unavailable pricing are counted separately. Older telemetry may have a known amount without a recorded pricing source. Retries are deduplicated for spans with valid trace and span IDs and for logs with a stable `log.record.uid`.

Use **Export data** on a report to open **Application Settings → Data Exports** with the current workspace and filters selected. Pick more reports to download their CSV files in the same ZIP.

Select rows in **Developer Spend** or the **Developer Roster** and choose **Edit selected** to update their team or USD monthly seat fee. Bulk edits apply to seats in the active workspace and are recorded in **Changes**.

Run `npm test` from `frontend` for report-date regression tests. Set `METIS_TEST_DATABASE_URL` to a PostgreSQL test database and run `python -m pytest` in `backend` to include migration and ingestion tests.

## License

Apache-2.0 — see [LICENSE](./LICENSE).
