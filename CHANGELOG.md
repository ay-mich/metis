# Changelog

All notable changes to **Metis** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **MAJOR (`X.0.0`)** — Incompatible API, schema, or deployment changes.
- **MINOR (`0.X.0`)** — Significant new features or backwards-compatible capabilities.
- **PATCH (`0.0.X`)** — Minor improvements, bug fixes, and maintenance updates.

---

## [Unreleased]

---

## [1.0.1] - 2026-11-29

### Fixed

- Limit concurrent ingest-key database lookups to preserve capacity for the dashboard and keep cached checks available.
- Bound the time spent recording authentication telemetry so it cannot stall sign-in or sign-out.

---

## [1.0.0] - 2026-11-29

### Security

- Bind local Compose to loopback. Shared deployments require HTTPS, authenticated sessions, separate database runtime roles, and authenticated, signed broker traffic.
- Add revocable dashboard sessions, an optional read-only viewer role, sign-in throttling, CSRF protection, security headers, and tighter request and upload limits.
- Expire newly issued ingest keys, constrain telemetry metadata, reduce stored login metadata, and enforce retention for operational data and audit records.
- Add a verifiable installer download and protect credential-bearing configuration writes and backups.
- Pin build inputs and add secret, static, dependency, image, infrastructure, and passive web checks to CI, with SBOMs and provenance for released images.

### Changed

- Authenticated dashboard API writes require `X-Metis-CSRF: 1`. Existing dashboard sessions must sign in again.
- The shared Caddy topology uses separate runtime database credentials and an external TLS/SASL broker. Existing local broker volumes require a supported, stepwise upgrade before using the new image.

---

## [0.18.0] - 2026-11-29

### Added
- **Internationalization & Regional Spelling (`i18next` + `react-i18next`, `locale` setting)**:
  - Installed `i18next` and `react-i18next` in the frontend with base `en-US` and regional `en-AU` / `en-GB` message catalogs (`frontend/src/i18n/`).
  - Added a persisted `locale` setting (`"auto" | "en-US" | "en-AU" | "en-GB"`, defaulting to `"auto"`) to `organizations.app_settings` (`GET/PUT /api/v1/settings`) with Pydantic validation, structured audit logging (`settings.updated`), and unit tests in `backend/tests/test_app_settings.py`.
  - Automatically derives `en-AU` from Australian/New Zealand timezones (e.g. `Australia/Sydney`) and `en-GB` from UK/Ireland timezones when set to **Automatic from timezone**, keeping time, currency, and UI text (navigation, headings, Settings, tooltips, and server-generated Insights findings) uniformly localized—with manual override support in **Application Settings** (`/settings`).

---

## [0.17.1] - 2026-11-29

### Fixed
- **Instance Health Layout (`frontend/src/pages/SystemHealth.tsx`)**: Expanded **Admin Login & Auth Activity** to full width and gave **Database Storage** a 2/3-width column alongside the **Runtime Configuration** card so long table names and row counts no longer squash.
- **Standalone Worker Telemetry (`backend/metis/worker_main.py`)**: Wired `PlatformTelemetryCollector` into the standalone Redpanda worker so consumed messages, deduplications, and stream DLQ events are recorded in split edge/worker deployments.

---

## [0.17.0] - 2026-11-29

### Added
- **Instance Health (Metis Self-Observability)**: Added a dedicated **Instance Health** section (`/system`, under Admin) styled like Metis's Insight pages so administrators can monitor the Metis instance itself:
  - **Database schema (`0010_platform_telemetry`)**: Added `platform_auth_events`, `platform_http_hourly`, `platform_pipeline_hourly`, `platform_dlq_events`, and `platform_instance_snapshots` tables, all scoped by `org_id` for Live/Demo isolation.
  - **Background telemetry collector (`backend/metis/platform_telemetry.py`)**: Captures low-cardinality HTTP traffic, inbound/outbound bandwidth, latency, rate-limit hits, ingest pipeline throughput/deduplication/flush latency, privacy-safe DLQ metadata (without raw payloads), admin login/logout events (without passwords), and periodic process memory/CPU/PostgreSQL pool snapshots.
  - **API & Insights (`GET /api/v1/system/health`, `PATCH /api/v1/system/dlq/{event_id}`)**: Aggregates platform metrics with automated insights (`compute_platform_health_insights`) detecting unresolved DLQ events, failed login spikes, bandwidth anomalies, HTTP/pipeline backpressure, and DB pool pressure. DLQ triage actions (`acknowledged`/`resolved`) record entries in `audit_logs`.
  - **Frontend UI (`frontend/src/pages/SystemHealth.tsx`)**: Displays `InsightsPanel`, 6 KPI cards with tooltips, 4 Recharts charts (Daily Bandwidth In/Out, Message Pipeline & DLQ, HTTP Traffic & Latency, Instance Memory & DB Ping), Endpoint Group breakdown, interactive DLQ triage table, Admin Login audit table, and PostgreSQL table storage breakdown.
  - **Demo Workspace parity (`backend/metis/sim.py`)**: Seeds 30 days of synthetic platform telemetry, DLQ events, admin login history, and runtime snapshots into the isolated Demo Workspace.

---

## [0.16.3] - 2026-11-29

### Fixed
- Kafka offset commits retain the membership that processed the batch, so pending commits cannot rewind offsets after a rebalance.
- PostgreSQL binding and codec errors leave events available for retry instead of quarantining healthy records.

---

## [0.16.2] - 2026-11-29

### Fixed
- **Strict Quarantine Classification (`backend/metis/ingest/stream.py`)**: Removed generic `ValueError`/`TypeError` from `_RECORD_SPECIFIC_DB_ERRORS` so unexpected writer bugs preserve offsets and surface as worker errors instead of sending healthy records to the DLQ.
- **Rebalance Generation Guard (`backend/metis/ingest/stream.py`)**: Tracked per-partition assignment generation in `_RebalanceTracker` so a consumer regaining a partition after a rebalance cannot seek or commit backward from a stale pre-rebalance batch.
- **Single Shared Publish Deadline (`backend/metis/ingest/stream.py`)**: Wrapped semaphore acquisition, all `send()` calls, and broker acknowledgements in one `asyncio.timeout(...)` so multi-record batches never exceed `STREAM_PUBLISH_TIMEOUT_SEC`.
- **Active Broker Readiness Probe (`backend/metis/ingest/stream.py`, `backend/metis/main.py`)**: Added `RedpandaProducer.check_ready()` via `force_metadata_update()` so `/readyz/ingest` and `/healthz` detect Redpanda outage and recovery even without ingest traffic.
- **Unspecified Sum Temporality Rejection (`backend/metis/ingest/otlp.py`, `backend/metis/ingest/installer.py`)**: Rejected `AGGREGATION_TEMPORALITY_UNSPECIFIED` sums alongside `CUMULATIVE` sums via OTLP `partial_success` and set explicit `DELTA` temporality on the Antigravity metric hook.

---

## [0.16.1] - 2026-11-29

### Changed
- **Unified Insights Panel & Section Header Consistency**:
  - Aligned `InsightsPanel` (`Cache Insights`, `Spend Insights`, `Adoption Insights`, `Seat Insights`, etc.) with `DataTable` and `ChartCard`: moved the title, headline, and action controls inside a single unified bordered card (`rounded-xl border border-slate-200 bg-white shadow-xs`) with matching `px-5 py-3.5` header spacing and an in-card footer bar for "Show more findings".
  - Removed leading icons before section titles across `InsightsPanel`, `ChartCard`, `SettingsSection`, `Adoption`, `AdoptionPatterns`, `UserDetail`, `UserActivityTable`, `SetupPage`, `AppSettingsPage`, and `ReportExportPage` so every section header follows one consistent typography-first style.

---

## [0.16.0] - 2026-11-29

### Added
- **Transactional Stream Replay Tracking (`0009_stream_replay_tracking`)**:
  - Added `ingest_stream_offsets` (`stream_id`, `topic`, `partition_id`, `record_offset`) claimed atomically inside the same PostgreSQL transaction as raw rows, seats, `audit_logs`, and `daily_user_stats` rollups, guaranteeing exact-once replay even for logs without provider IDs and delta metric points.
  - Added retention pruning for `ingest_stream_offsets` (`STREAM_REPLAY_RETENTION_DAYS`, default `30`).
- **OTLP Metric Temporality Enforcement**:
  - Accepted `DELTA` counters and gauges while explicitly rejecting unsupported `CUMULATIVE` sum points via OTLP `ExportMetricsServiceResponse.partial_success` (continuing to accept valid points in mixed requests).
- **Rebalance-Safe Consumer, Single-Record Quarantine & Worker Supervision**:
  - Refactored `RedpandaConsumerWorker` to process partitions independently with a `ConsumerRebalanceListener`, explicit per-partition `OffsetAndMetadata` commits, safe revocation handling on seek/commit, binary-split single-record quarantine for deterministic DB constraint errors, and privacy-safe DLQ metadata envelopes omitting raw bytes for undecodable payloads.
  - Supervised the consumer task in `worker_main.py` (non-zero exit on fatal error, bounded shutdown timeout) and exposed worker progress (`worker_state`, `oldest_unprocessed_event_age_sec`, `offset_commit_failures`, `dlq_count`) on `:8001/healthz` wired into Docker Compose and AWS ECS health checks.
- **Bounded Ingest Edge & Split Health Probes**:
  - Added bounded publish deadline (`STREAM_PUBLISH_TIMEOUT_SEC`) and in-flight semaphore (`STREAM_MAX_INFLIGHT_PUBLISHES`) on `RedpandaProducer`, retryable `503` + `Retry-After` on DB auth outages (keeping `401` for verified invalid keys), and split `/livez`, `/readyz/ingest`, `/readyz/dashboard`, and `/healthz` probes.
- **CI Failure-Recovery Job**: Added a `failure-recovery` GitHub Actions job running real Redpanda + PostgreSQL replay and quarantine integration tests (`backend/tests/test_reliability_hardening.py`).

---

## [0.15.2] - 2026-11-29

### Changed
- **Dark Mode Surface Elevation, Borders & Table Legibility**:
  - Established a clear 4-step dark-mode elevation hierarchy in `frontend/src/index.css` (deeper `#080c14` canvas, elevated `#121a29` cards with subtle top-edge specular highlight + depth shadow, `#172133` secondary/header strips, and recessed `#0b101b` form inputs) so KPI tiles, chart cards, and panels have crisp, understated boundaries.
  - Raised dark-mode container borders (`#2b3952`), row dividers (`#222f45`), and control borders (`#3c4e6e`) for effortless visual separation without harsh contrast.
  - Styled dark-mode table headers (`#182336` with `#324361` bottom border and brighter `#cbd5e1` labels), highlighted active sorted columns (`aria-sort`), and increased inactive sort icon visibility in `DataTable.tsx`.

---

## [0.15.1] - 2026-11-29

### Fixed
- **Redpanda Consumer DLQ Deduplication (`backend/metis/ingest/stream.py`)**: Deferred DLQ publishing of malformed records until after transient PostgreSQL flush errors are ruled out so a DB outage seek-back never publishes duplicate DLQ entries for the same malformed offset.
- **OTLP Edge Broker Unavailability Status (`backend/metis/ingest/router.py`)**: Return HTTP `503 Service Unavailable` when Redpanda publishing fails in streaming mode (while keeping `429 Too Many Requests` when the in-memory queue is full).

---

## [0.15.0] - 2026-11-29

### Added
- **Redpanda (Kafka Protocol) Durable Streaming Ingest & Dead-Letter Queue**:
  - Added `backend/metis/ingest/stream.py` (`RedpandaProducer`, `RedpandaConsumerWorker`, privacy-first JSON envelope serialization) powered by `aiokafka` with `acks="all"`, idempotent publishing partitioned by `org_id`, exponential-backoff retries, manual offset commits after PostgreSQL `COPY`, and automatic Dead-Letter Queue (`metis.otlp.dlq`) routing for malformed or unflushable records.
  - Added standalone horizontally-scaled consumer entrypoint (`backend/metis/worker_main.py`) and `METIS_RUN_MODE` (`all` | `edge` | `worker`) plus `INGEST_BACKEND` (`redpanda` | `kafka` | `memory`) and TLS/SASL settings for Redpanda Cloud, Confluent Cloud, and AWS MSK.
  - Updated `docker-compose.yml` to run the full 5-service stack: `postgres`, `redpanda`, `redpanda-console` (`:8080`), stateless `metis` OTLP Edge (`:8000`), and dedicated `metis-worker` consumer.
  - Extended `/api/v1/health` with live streaming status (`ingest_backend`, `run_mode`, `stream_connected`, `messages_published`, `messages_consumed`, `dlq_count`).
- **Terraform Infrastructure as Code (`infra/terraform/`)**:
  - Added `infra/terraform/environments/local/` (Docker provider provisioning the full Metis + Postgres + Redpanda + Redpanda Console + worker stack).
  - Added `infra/terraform/environments/aws-saas/` (production AWS ECS Fargate stateless `metis-edge` + `metis-worker` services, RDS PostgreSQL 16, ALB, Secrets Manager, and SASL/SSL Redpanda Cloud / Kafka integration).

---

## [0.14.0] - 2026-11-29

### Added

- Adoption reports support daily, weekly, and monthly views using the active workspace filters.
- Select developers in Spend or Seat Utilization to edit their team and monthly seat fee together, with an audit entry for each batch.
- Application Settings offers a single download for any combination of CSV reports. Export links preselect the report and carry over workspace filters.
- Display Currency supports automatic AUD for Australian timezones and a USD or AUD override. Converted amounts use a dated ECB reference rate.

### Changed

- Findings show their first three rows in the page with a control for additional rows. Insights navigation is always visible in the sidebar.
- Home offers setup actions in its empty state when no provider is configured.
- Spend by Team and Developer Spend use separate full-width tables with compact mobile layouts.
- Settings uses stacked sections and shared form rows, buttons, and headings.
- Event timestamps display daylight-saving-aware timezone abbreviations. The activity heatmap honors the workspace clock format.

---

## [0.13.0] - 2026-11-28

### Added

- Spend reports distinguish reported, estimated, historical, and unavailable request prices in USD. Pricing coverage is visible by model.
- PostgreSQL enforces tenant references and valid telemetry counts, costs, and durations. Retries with stable log or span IDs are counted once, including in rollups.
- Added retry controls for failed analytics loads, plus PostgreSQL integration tests and frontend UTC date-boundary tests in CI.

### Fixed

- Relative and custom reports use the same UTC calendar boundaries. Weekly reporting respects workspace week start and marks partial weeks.
- Suppressed spend comparisons with missing prices and adoption forecasts without enough complete weeks. Aligned cache findings with the configured target and corrected several seat, session, and tool denominators.
- Home shows KPIs before findings. Seat Utilization displays license fees separately from known API costs.
- Creating a monthly partition moves any matching default-partition rows atomically.

### Security

- Startup and OTLP parser errors omit raw ingest keys and payload details. Create keys in the dashboard or supply an initial key through configuration.

---

## [0.12.0] - 2026-11-28

### Added
- Dedicated Productivity, MCP, and Reliability pages are available under the collapsible Insights navigation.
- Seat Utilization links directly to the searchable developer roster. Profile links in the roster, Spend, and Cache Efficiency carry workspace and date/provider filters.

### Changed
- Spend includes model reasoning tokens and right-sizing estimates. Weekly Adoption includes engagement cohorts and the hourly activity heatmap, and Cache Efficiency surfaces savings opportunities.
- Findings show explanations and suggested next steps inline. Review status is saved per workspace in the browser.
- Insights pages request only the relevant analytics from the existing API. Saved links to the former combined page open Productivity.

### Fixed
- Weekly Adoption respects the selected date range, including relative presets.
- MCP, reasoning token, and right-sizing totals include all matching telemetry, even when the detail tables show the highest-ranked rows.

---

## [0.11.0] - 2026-11-28

### Added
- **Application Settings & Localization (`/settings`, `GET/PUT /api/v1/settings`)**:
  - Added Alembic migration `0007_app_settings` (`organizations.app_settings JSONB`) to persist per-workspace localization and analytics defaults while keeping all PostgreSQL telemetry timestamps canonically stored in **UTC (`TIMESTAMPTZ`)**.
  - Added a dedicated **Application Settings** page under **Admin** in the sidebar (distinct from **Agent Setup** `/setup`) with:
    - Searchable IANA **Display Timezone** selector (including `Australia/Sydney` and browser auto-detection) with a live UTC vs. local clock preview.
    - **Date Format** (`YYYY-MM-DD`, `DD/MM/YYYY`, `MM/DD/YYYY`, `28 Nov 2026`), **Time Format** (24h / 12h), and **Week Starts On** (Monday / Sunday).
    - **Workspace & Analytics Defaults**: Organization Name, Default Date Range, Seat Dormancy Threshold, Prompt Cache Hit Ratio Target (%), and Default Monthly Seat Cost (USD).
    - **Appearance** selector (System / Light / Dark) synced with the header toggle, plus read-only Storage & Privacy confirmation.
  - Applied configured timezone and formatting across the Activity Cadence Heatmap (SQL `AT TIME ZONE`), Changes audit log, Activity tables, Seat Utilization, and Cache Efficiency target line.
  - Recorded structured audit log diffs (`settings.updated`) on every settings mutation and added unit tests in `backend/tests/test_app_settings.py`.

---

## [0.10.3] - 2026-11-28

### Changed
- **Table-Based Collapsible Insights Panel (`frontend/src/components/InsightsPanel.tsx`)**:
  - Replaced the tile grid with a compact, scalable semantic table inside the collapsible `<details>` disclosure, supporting 10+ insights cleanly in both light and dark modes.
  - Added Positive/Negative/Critical/Info signal indicators alongside category labels, bold metric values, and an expandable **"Why?"** detail row explaining why each insight matters and suggested next steps.
  - Added per-row **"Mark as done"** closeout buttons, multi-select checkboxes with **"Mark selected done"**, **"Mark all as done"**, and a **"Show done / Restore"** toggle persisted in `localStorage`.
  - Removed the 4-insight display cap across backend insight generators and Home Overview so all computed insights are visible.

---

## [0.10.2] - 2026-11-28

### Fixed
- **Codex Installer Script (`GET /setup/install.sh`)**: Fixed a Python f-string brace-escaping `SyntaxError` in `configure_codex_toml` (`headers = { Authorization = "Bearer ..." }`) that caused `--agent codex` to fail during setup, and added regression tests validating all embedded Python heredocs and end-to-end Codex TOML generation.

---

## [0.10.1] - 2026-11-28

### Added
- **Shared Dark-Mode-Aware UI Kit (`frontend/src/components/ui/`)**:
  - Added reusable `AlertBanner`, `ChartCard`, and `SelectableCard` primitives (plus barrel exports alongside `KpiCard`, `DataTable`, `InfoTooltip`, and `InsightsPanel`) styled natively with CSS `light-dark()` tokens in `frontend/src/index.css`.
  - Added centralized `useChartTheme()` hook (`frontend/src/lib/chartTheme.ts`) backed by instant same-tab theme subscription in `frontend/src/lib/theme.ts` so every Recharts visualization (gridlines, axis ticks, area fills, series colors, hover cursors, and tooltips) adapts live when toggling light/dark mode.

### Fixed
- **Dark Mode Visual Polish Across All Pages**:
  - Replaced hardcoded light-mode gradient and opacity classes in the collapsible `InsightsPanel` with theme-native `.metis-insights-panel` / `.metis-insight-card` styling.
  - Refactored `SetupPage`, `OnboardingModal`, `ProviderDetail`, `AgentInstallCard`, and `ApiKeysSettings` to use `AlertBanner` and `SelectableCard`, fixing low-contrast privacy alerts, amber key banners, and provider selection cards in dark mode.
  - Migrated all Recharts graphs and the Activity Cadence Heatmap across `DeepInsights`, `HomePage`, `SpendTokenBurn`, `CacheEfficiency`, `WeeklyAdoption`, `SeatUtilization`, `UserDetail`, and `ApiKeysSettings` to `ChartCard`, `useChartTheme()`, and dark-aware heatmap ramps.

---

## [0.10.0] - 2026-11-28

### Added
- **Complete OTLP Telemetry Coverage (`GET /api/v1/deep-insights` & Productivity & MCP)**:
  - **Reasoning / Thinking Token Split**: Added Alembic migration `0006_reasoning_tokens` (`api_events.reasoning_tokens`), OTLP log/trace extraction across Claude Code, Codex, Gemini CLI, Copilot, OpenCode, Cursor, Cline, and OpenRouter, and a model-level thinking token share breakdown.
  - **Model Right-Sizing / Cost Optimization Score**: Detects short 1–2 turn sessions run on expensive frontier models (`opus`, `gpt-5`, `o3`, `pro`) and estimates monthly savings (~70% reduction) from routing them to mid-tier models.
  - **Model Latency Percentiles & Rate-Limit Reliability**: Computes P50, P95, and P99 response durations plus HTTP `429`/`529` rate-limit and overload error counts per model and provider.
  - **Tool Latency & Error Hotspots**: Ranks agent tools by execution failure rate, developer rejection rate, average latency, and P95 duration to pinpoint workflow friction.
  - **Client Version Drift (IT Fleet Hygiene)**: Tracks active users, requests, and last-seen timestamps per provider, surface, and CLI/IDE client version.
  - Added Demo Workspace parity (`backend/metis/sim.py`) and tooltips for every new KPI card and table in `frontend/src/lib/tooltips.ts`.

---

## [0.9.0] - 2026-11-28

### Added
- **Dark Mode Support**:
  - Added full dark mode theming across all pages, KPI cards, tables, charts (Recharts gridlines, labels, and tooltips), filter popovers, native dialogs, and form controls, respecting OS `prefers-color-scheme` by default.
  - Added zero-FOUC `<meta name="color-scheme" content="light dark">` initialization in `frontend/index.html` mapped to CSS `color-scheme` and `light-dark()` tokens in `frontend/src/index.css`.
  - Added an accessible two-state **Light / Dark theme toggle** (`frontend/src/components/ThemeToggle.tsx`) in the top-right header bar (always available across Insights and Admin pages) with cross-tab `localStorage` sync and automatic return-to-system behavior.

---

## [0.8.0] - 2026-11-28

### Added
- **Deep Insights, Productivity & MCP View (`/insights`, `GET /api/v1/deep-insights`)**:
  - **Code Productivity**: Surfaces OTLP `lines_of_code` (added/removed/net), `commits`, `prs`, and `LOC / commit` with daily trend chart and sortable per-team table.
  - **MCP Server Analytics**: Automatically parses `MCP:<server>` and `mcp__<server>__<tool>` tool calls in PostgreSQL to report MCP share, calls, active users, accept rates, success rates, and average latency per MCP server.
  - **Session Depth Distribution**: Computes median, P90, and average turns per session, avg cost/duration per session, and a 5-bucket session-depth histogram (`1–2`, `3–5`, `6–15`, `16–30`, `31+` turns).
  - **Activity Cadence Heatmap**: 7×24 day-of-week × hour (UTC) request and active-user intensity matrix with peak hour callout.
  - **Adoption Maturity Cohorts**: Segments seats into `Power`, `Regular`, `Casual`, and `Dormant` cohorts overall and per team.
  - Added Demo Workspace productivity seeding (`loc_added`, `loc_removed`, `commits`, `prs`) in `backend/metis/sim.py` for Live & Demo parity.
- **Enterprise Integrations Roadmap**: Added `ROADMAP_INTEGRATIONS.md` documenting planned non-OTLP enterprise integrations (Vendor Admin/Billing APIs, Okta/Entra/Google Workspace SCIM sync, GitHub/GitLab PR metadata, automated Slack/email digests & budget alerts, and FinOps exports).

---

## [0.7.1] - 2026-11-28

### Fixed
- **Sticky Viewport-Height Sidebar**: Fixed the desktop sidebar (`sticky top-0 h-dvh overflow-y-auto`) so it stays locked to the viewport height instead of stretching with tall pages, keeping the bottom-anchored **Admin** section (`API Keys`, `Settings & Setup`) and version footer always visible while scrolling.

---

## [0.7.0] - 2026-11-28

### Added
- **Automated Insights, Forecasting & Anomaly Detection (`backend/metis/analytics/insights.py`)**:
  - Computed deterministic statistical insights, forecasts, z-score anomalies, concentration metrics, and efficiency benchmarks directly on existing `/api/v1/seats`, `/api/v1/spend`, `/api/v1/cache`, and `/api/v1/adoption` responses with zero additional database queries.
  - Added a reusable, collapsible **Insights & Outliers** panel (`frontend/src/components/InsightsPanel.tsx`) built on native HTML `<details>`/`<summary>` with persisted collapse state at the top of **Home Overview**, **Seat Utilization**, **Spend & Tokens**, **Cache Efficiency**, and **Weekly Adoption**.
- **Inline Report Charts & Calculated Columns**:
  - **Spend & Tokens**: Upgraded daily spend chart to include a 7-day projected spend forecast, daily average reference line, and flagged spend spike markers; added calculated **Cost / Req**, **Cache Hit %**, and **Share of Spend** (with `≥2× median` outlier badges) columns to the Top Spenders table.
  - **Seat Utilization**: Added **Team Utilization & Dormancy** stacked bar chart, **Engagement Distribution** breakdown (Power / Regular / Light / Dormant), and calculated **Engagement** tier and **Total Cost** columns.
  - **Cache Efficiency**: Added a 70% target benchmark line and drop-anomaly markers to the daily cache hit chart, plus **vs. Org Avg** variance and **Est. Upside** savings columns.
  - **Weekly Adoption**: Added **Weekly Engagement Depth (Hours/Dev) & API Error Rate (%)** chart and calculated **Share** and **Trust / Friction Signal** columns on the Top Tool Calls table.
- **Tests & Tooltips**:
  - Added unit tests in `backend/tests/test_insights.py` covering forecasting, anomaly detection, engagement tiers, cache upside, tool friction, and empty/zero-denominator edge cases.
  - Registered tooltips in `frontend/src/lib/tooltips.ts` for all new charts, panels, and calculated columns.

---

## [0.6.0] - 2026-11-28

### Added
- **Prominent Multi-Select Provider Filter Bar**: Added a dedicated, always-visible provider scope ribbon (`ProviderFilterBar`) below the header across Overview, Insights, and User Detail views so you can toggle one, multiple, or all coding agent providers in a single click.
- **Multi-Select Team Filter**: Replaced the single-select Team dropdown with `TeamMultiSelect`, a native viewport-aware popover supporting selecting multiple teams at once.
- **Relative + Custom Date Range Picker**: Replaced the fixed lookback dropdown with `DateRangePicker`, supporting relative presets (`Last 7/14/30/90 days`) and custom `Start Date` / `End Date` ranges, synced in URL query parameters (`?start=YYYY-MM-DD&end=YYYY-MM-DD`).
- **Backend Multi-Filter & Date-Window Support**: Extended `/api/v1/seats`, `/api/v1/spend`, `/api/v1/cache`, `/api/v1/adoption`, `/api/v1/users/{id}`, `/api/v1/users/{id}/events`, and `/api/v1/changes` to accept comma-separated multi-select `agent` / `team` filters (`ANY($N::text[])`) and optional `start_date` / `end_date` bounds.

---

## [0.5.1] - 2026-11-28

### Changed
- **Sidebar Information Architecture**: Grouped primary sidebar navigation into **Overview** (`Home`, `Changes`), **Insights** (`Seat Utilization`, `Spend & Tokens`, `Cache Efficiency`, `Weekly Adoption`), and a bottom-anchored **Admin** section (`API Keys`, `Settings & Setup`) separated by a divider.

---

## [0.5.0] - 2026-11-28

### Added
- **URL Routing & Refresh Persistence**:
  - Added History API URL routing (`frontend/src/lib/router.ts`) with clean paths for every page and detail view (`/`, `/changes`, `/seats`, `/spend`, `/cache`, `/adoption`, `/keys`, `/keys/:keyId`, `/setup`, `/setup/providers/:providerId`, and `/users/:userIdentifier`).
  - Synced active global filters (`agent`, `team`, `days`, `workspace`) in URL query parameters so refreshing the browser stays on the exact page and filter state, links are shareable, and browser Back/Forward navigation works natively.
  - Added a responsive mobile slide-over navigation drawer (`< md`) with Escape and backdrop dismiss.

### Changed
- **Navigation & UI Accessibility Best Practices**:
  - Upgraded sidebar navigation to semantic `<ul>/<li>` with real `<a href>` links, `aria-current="page"`, a non-color active indicator bar, and Cmd/Ctrl+Click new-tab support.
  - Added a keyboard-accessible "Skip to main content" link (`#main-content`) and consistent `:focus-visible` focus rings across header and navigation controls.
  - Added `scope="col"` and `aria-sort` attributes to `DataTable` column headers, `aria-pressed` to the Live/Demo workspace switcher, and proper `<label>`/`autocomplete`/`role="alert"` semantics to the admin login form.
  - Kept `document.title` synchronized across all views including Provider Detail, and reset scroll position on page transitions.

---

## [0.4.0] - 2026-11-28

### Added
- **Provider Detail & OpenTelemetry Signal Inspector**:
  - Added `backend/metis/ingest/providers.py` defining the authoritative OTLP endpoints (`/v1/logs`, `/v1/metrics`, `/v1/traces`), capability matrices, signal specs, and dashboard view mappings for all 8 supported coding agent providers.
  - Added `GET /api/v1/providers/{agent_id}` returning provider lifecycle status (`enabled_since`, `first_seen_at`, `last_seen_at`), live capture counts per OTLP signal, models/surfaces observed, and Metis view mappings.
  - Added `POST /api/v1/providers/{agent_id}/test` dry-run scenario runner that exercises the real OTLP parser and server-side privacy allowlist with canary secrets (verifying zero prompt/argument leakage without mutating production data).
  - Added **Provider Detail & Signal Inspector** page (`frontend/src/pages/ProviderDetail.tsx`) accessible from every provider card in **Settings & Agent Setup**, with searchable/sortable signal status table, clickable deep links into filtered Metis views, dry-run test runner, and inline install/MDM/uninstall card.
- **Fixed**:
  - Updated VS Code GitHub Copilot 1-line installer and manual snippets to write `github.copilot.chat.otel.headers`, `protocol`, `serviceName`, and `captureContent` directly into VS Code User `settings.json` so macOS GUI VS Code doesn't depend on `~/.zshrc`.

---

## [0.3.0] - 2026-11-28

### Added
- **Application Versioning & Changelog**:
  - Introduced `CHANGELOG.md` following Keep a Changelog and Semantic Versioning 2.0.0.
  - Synced application version (`0.3.0`) across `backend/metis/__init__.py`, `backend/pyproject.toml`, `backend/metis/main.py`, and `frontend/package.json`.
  - Exposed the running backend version in `/api/v1/auth/status` and `/api/v1/health`, and displayed the version badge in the sidebar footer.
- **In-App Changes (Workspace Audit Log)**:
  - Added `audit_logs` PostgreSQL table via Alembic migration `0005_audit_logs` with indexes for fast time- and category-filtered queries.
  - Added automatic audit recording for workspace mutations with timestamp, actor, category, target, human-readable summary, and structured before/after diffs:
    - Accounts & seats: new accounts auto-discovered from OTLP telemetry, CSV roster imports, display name edits, team label changes, and license status toggles.
    - Budget & cost: monthly seat cost updates.
    - Providers: coding agent providers added or removed in Settings, plus onboarding completion.
    - API keys: ingest keys created, renamed/team-reassigned, and revoked.
  - Added `GET /api/v1/changes` endpoint with date-range, category, actor, and search filters.
  - Added **Changes** page in the sidebar right underneath **Home**, featuring summary KPI cards, category filter pills, actor filter, structured before → after diff badges, clickable user links, and CSV export.
  - Added realistic sample change history seeding for the isolated Demo Workspace.

---

## [0.2.0] - 2026-11-28

### Added
- **Multi-Agent OTLP Support**:
  - Extended OTLP receiver and privacy allowlist to support Claude Code, OpenAI Codex, Gemini CLI, OpenRouter, GitHub Copilot, OpenCode, Cursor, and Cline.
  - Added Alembic migrations `0002_multi_agent_support`, `0003_ingest_key_stats`, and `0004_agent_type_reporting`.
  - Added 1-line shell installer script endpoint for agent onboarding.
- **Per-Provider Analytics & User Detail**:
  - Added global provider filtering across Seat Utilization, Spend & Tokens, Cache Efficiency, and Weekly Adoption dashboards.
  - Added per-user detail profile view with inline editing for display name, team label, monthly seat cost, and license status.
  - Added Home overview page and first-run onboarding modal.
- **API Key Usage Telemetry & Management**:
  - Added per-key ingest telemetry (requests, errors, latency, events, payload bytes, signal breakdown) and dedicated API Keys management UI.
- **UI & UX Foundations**:
  - Added reusable sortable/searchable `DataTable` component, native Popover tooltips (`InfoTooltip`), and centralized agent catalog.
  - Added isolated Demo Workspace switcher (`Live Workspace` vs. `Demo (120-Seat Sample)`).

---

## [0.1.1] - 2026-11-27

### Added
- CSV export support on Seat Utilization and Spend & Token Burn views.
- Automatic Demo Mode seeding (`METIS_DEMO_MODE=true`) for 120-seat synthetic telemetry.
- GitHub Actions CI workflow (`.github/workflows/ci.yml`).
- Caddy reverse-proxy TLS deployment configuration (`Caddyfile`, `docker-compose.caddy.yml`).

### Fixed
- Resolved Alembic logging configuration overriding application log handlers on startup.

---

## [0.1.0] - 2026-11-27

### Added
- Initial Phase 1 MVP: zero-proxy OTLP/HTTP (`http/protobuf`, `http/json`, `gzip`) receiver for Claude Code telemetry.
- Strict server-side privacy allowlist stripping prompts, responses, code, and tool arguments in memory.
- PostgreSQL 16 schema with automatic monthly table partitioning (`0001_initial_schema`).
- Core analytics views: Seat Utilization, Spend & Token Burn, Prompt Cache Efficiency, Weekly Adoption Trends, and Setup & Settings.
- Optional password authentication (`AUTH_MODE=password`), write-only ingest key enforcement, and sliding-window ingest rate limiting.
