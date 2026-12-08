# Metis

[![CI](https://github.com/ay-mich/metis/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ay-mich/metis/actions/workflows/ci.yml) [![Latest release](https://img.shields.io/github/v/release/ay-mich/metis)](https://github.com/ay-mich/metis/releases/latest) [![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

Metis is a self-hosted, privacy-first analytics dashboard for AI coding agents. Point your engineering team's agents directly at Metis over OpenTelemetry to track adoption, dormant licenses, API spend, prompt cache savings, MCP tool usage, and model reliability—without an LLM proxy or third-party SaaS.

- **Multi-agent OTLP/HTTP support.** Configure Claude Code, OpenAI Codex, Gemini CLI, GitHub Copilot, and OpenCode in **Agent Setup**, and verify arriving signals in **Telemetry Coverage**.
- **Spend, model mix, and license reclamation.** Surface idle seats with reclaimable subscription spend, trace API burn by model, team, and developer, and quantify prompt cache savings.
- **Adoption, reliability, and MCP visibility.** Compare daily, weekly, and monthly active users, spot model latency and `429`/`529` rate limits, and track MCP servers, tool failures, and imported delivery metrics.
- **Privacy-first by default.** The receiver drops prompts, responses, code snippets, and tool arguments in memory before Redpanda or PostgreSQL; admins can opt in to isolated content capture with 1–90 days of retention.
- **Self-hosted on your infrastructure.** Powered by FastAPI, Redpanda, PostgreSQL, and React ([architecture guide](./docs/ARCHITECTURE.md)). Run locally with Docker Compose or follow the [Terraform deployment guides](./infra/terraform/README.md).

![Metis workspace overview showing synthetic seat utilisation, API requests, tool calls, and daily activity](./docs/images/demo-overview.webp)

*Built-in **Acme Corp (Demo)** workspace using synthetic telemetry.*

[Quick start](#quick-start-docker-compose) · [Demo workspace](#demo-workspace) · [Architecture](./docs/ARCHITECTURE.md) · [API collections](./api/collections/README.md) · [Changelog](./CHANGELOG.md)

**Dashboard walkthrough**

![Walkthrough of Metis demo workspace: drilling from license reclamation into seat utilization and developer detail, inspecting spend and cache efficiency, filtering by team, and checking MCP and multi-agent telemetry coverage](./docs/images/demo-walkthrough.gif)

## Inside Metis

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="./docs/images/demo-spend.webp">
        <img src="./docs/images/demo-spend.webp" alt="Metis Spend & Tokens view showing API spend, 30-day forecast, and cost by model">
      </a>
      <br>
      <strong>Spend &amp; Tokens</strong> — Track reported and estimated API spend, 30-day burn forecasts, and high-tier model cost skew across teams.
    </td>
    <td width="50%" valign="top">
      <a href="./docs/images/demo-seats.webp">
        <img src="./docs/images/demo-seats.webp" alt="Metis Seat Utilization view showing active seats, dormant licenses, and reclaimable spend">
      </a>
      <br>
      <strong>Seat Utilization</strong> — Surface dormant seats and reclaimable spend alongside weekly stickiness and team engagement.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="./docs/images/demo-cache.webp">
        <img src="./docs/images/demo-cache.webp" alt="Metis Cache Efficiency view showing cache hit ratio, net savings, and low-cache cohorts">
      </a>
      <br>
      <strong>Cache Efficiency</strong> — Measure prompt cache hit ratios, net dollar savings after cache writes, and low-cache outliers.
    </td>
    <td width="50%" valign="top">
      <a href="./docs/images/demo-telemetry.webp">
        <img src="./docs/images/demo-telemetry.webp" alt="Metis Telemetry Coverage view showing provider signal coverage and OTLP endpoints">
      </a>
      <br>
      <strong>Telemetry Coverage</strong> — Verify which coding agents, transports, and OTLP metrics are actively reporting across your workspace.
    </td>
  </tr>
</table>

## Quick start (Docker Compose)

Install Docker with the Compose plugin, then clone and start Metis:

```bash
git clone https://github.com/ay-mich/metis.git
cd metis
cp .env.example .env
docker compose up -d --build --wait
```

Open [the dashboard](http://localhost:8000). To explore synthetic data, follow [Demo workspace](#demo-workspace). To connect your own agents, create an ingest key under **API Keys** and follow **Agent Setup**. New keys expire after 90 days by default; copy the key when it is first displayed.

For a shared instance or an upgrade, follow the [deployment security guide](./docs/SECURITY.md). To open the optional local Redpanda Console, run `docker compose --profile diagnostics up -d redpanda-console`.

### Demo workspace

Set `METIS_DEMO_MODE=true` in `.env` and run `docker compose up -d --wait`. Choose **Acme Corp (Demo)** from the workspace switcher to explore the read-only, synthetic 120-seat workspace. It uses its own PostgreSQL organisation ID, and Metis rejects ingest keys belonging to the demo organisation.

To hide it from the workspace list in the current browser, open **Demo Settings** and choose **Remove Demo**. You can restore it from **Profile**. Set `METIS_DEMO_MODE=false` and recreate the web container to disable the demo for the installation.

### Try the API in Bruno or Postman

Open the [Metis API collections](./api/collections/README.md) for ready-to-run requests covering health, authentication, dashboard reads, workspace changes, and telemetry ingestion.

### Deploy with Terraform

See [infra/terraform/README.md](./infra/terraform/README.md) for both the local Docker Terraform environment (`infra/terraform/environments/local`) and the production AWS SaaS environment (`infra/terraform/environments/aws-saas`).

### Load-test a disposable workspace

The `metis-sim` command sends synthetic telemetry through the receiver to the workspace owning the supplied ingest key. Use it against a disposable development instance:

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

Run `npm test` from `frontend` for browser-client and reporting regression tests. Set `METIS_TEST_DATABASE_URL` to a disposable PostgreSQL instance and run `python -m pytest` in `backend` to include migration, database-role, and ingestion tests.

## Reporting conventions

- **Time zones & calendars:** The workspace time zone applies to displayed timestamps, report date filters, calendar buckets, and CSV exports. Relative ranges include the current workspace day, and custom ranges include both dates. Adoption can be grouped by day, week, or month, and week starts are configurable. Metis stores event timestamps in UTC; historical aggregates without retained event timestamps keep their original stored date.
- **Currency & pricing:** Costs are stored and exported in USD. Automatic display uses AUD for Australian timezones, with an optional USD override. AUD amounts are indicative conversions using the quoted date’s [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) throughout the selected report. USD totals include provider-reported amounts, model-catalog estimates, and known historical amounts, while requests with unavailable pricing are counted separately (older telemetry may have a known amount without a recorded pricing source). Retries are deduplicated for spans with valid trace and span IDs and for logs with a stable `log.record.uid`.
- **Exports, insights & bulk seat edits:** Use the download icon in the report header to open **Application Settings → Data Exports** with the current workspace and filters selected, and pick more reports to download their CSV files in the same ZIP. Administrators can include Prompt Captures metadata; captured text and tool arguments stay in the Prompt Captures view. **Overview → All Insights** lists findings with links to the source reports—select several findings to mark them done together or recover them under **Show reviewed**. Select rows in **Developer Spend** or the **Developer Roster** and choose **Edit selected** to update their team or USD monthly seat fee; bulk edits apply to seats in the active workspace and are recorded in **Changes**.
- **Telemetry Coverage & client exporters:** **Health → Telemetry Coverage** shows reporting agents first and scopes coverage to the selected dates, while **Last Seen** reflects retained history. Open **Receiver Diagnostics** for observed signals and **Metric Reference** for metric names the receiver understands. **Health → System Health** shows receiver and pipeline diagnostics to administrators within their access scope. Provider details break down request counts by client surface and token usage; Spend, Reliability, MCP, and Productivity show exporter measurements alongside request and tool event reports.
  - Codex setup enables a trace timing exporter alongside logs and metrics.
  - OpenCode setup collects log events (enabling `capturePromptInLogs` only when the workspace uses Full Content Capture) and flushes aggregate metrics every 15 seconds.
  - For VS Code's separate [Copilot Agent Host exporter](https://code.visualstudio.com/docs/agents/guides/monitoring-agents#configure-dynamic-headers), configure the Metis endpoint and an ingest authorization header through the managed headers provider; client content capture follows the workspace's privacy mode (`captureContent` in VS Code / `logPrompts` in Gemini CLI / `OTEL_LOG_USER_PROMPTS` in Claude Code).

### Import provider and delivery reports

Workspace administrators can upload a JSON array in **Application Settings → Import Provider & Delivery Reports**. The endpoint is `POST /api/v1/report-import/{dataset}` with `billing`, `adoption`, or `delivery` as the dataset. Files are limited to 2,000 rows and 1 MiB. Each import reports how many rows changed, and repeating the same file has no effect.

| Dataset | Record fields and reporting grain |
| --- | --- |
| Billing | One daily value per `day`, `source`, `measure`, `unit`, and optional `team_name`. Supply `amount` in the original currency, credits, or `aiu`. Use `billed` or `estimated` for currency and `consumed` for usage units. |
| Adoption | One daily value per `day`, `source`, `measure`, and optional `team_name`. Supply the integer `amount` reported by the provider. |
| Delivery | One snapshot per `kind` and stable `reference`. Supply `occurred_at` with an explicit offset, plus PR milestones and first CI outcome or production deployment milestones. Supply `agent_type` only when explicitly attributed. Metis hashes the reference before persistence. |

The UI includes a sample for each dataset. Aggregate provider exports to the documented grain before uploading. Reimport a complete row to update it. Leave `team_name` empty for a workspace-wide record. Billing sources and units remain individually visible alongside telemetry in Spend. Daily provider adoption appears in Adoption, and imported PR and deployment outcomes appear in Productivity. Use PR metadata, timestamps, counts, and outcomes for delivery imports.

## Upgrading & Backups

Back up PostgreSQL before upgrading Metis or changing retention settings. Store backups in a private directory outside the checkout:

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

The [release notes](https://github.com/ay-mich/metis/releases/latest) include the published Linux `amd64` container image and verification instructions. Set `METIS_IMAGE` in `.env` to the exact image reference, then run `docker compose pull metis metis-worker` and `docker compose up -d --no-build --wait` from the matching checkout. Use the source build on ARM64.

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
