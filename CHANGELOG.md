# Changelog

All notable changes to **Metis** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **Pre-1.0 (`0.x.y`)** — Metis is in pre-release development. Breaking changes and new feature milestones increment the **MINOR (`0.X.0`)** version; standalone bug-fix releases increment **PATCH (`0.x.Y`)**.
- **`1.0.0` & MAJOR (`X.0.0`)** — Reserved for an explicit, maintainer-approved stable/public release (and subsequent breaking major releases).
- **Release cadence** — Day-to-day changes accumulate under `## [Unreleased]` and are rolled into a numbered version only when cutting a milestone release.

---

## [Unreleased]

### Changed
- **Resilient Spend Insights & Drop Anomaly Detection**: Updated `compute_spend_insights` (`backend/metis/analytics/insights.py`) to compute forecasts, anomalies, model cost skew, and spend concentration on known spend whenever priced request coverage is at least 80% (retaining the incomplete-coverage warning highlight and noting partial coverage), added downward spend drop anomaly detection (`z <= -1.8` on days with meaningful baseline spend and sufficient daily coverage) with weekday/weekend-aware baselines, and plotted spend drops distinctly on `SpendTokenBurn`.
- Made CI security and dependency scans (Semgrep, Trivy IaC, runtime `pip-audit`/`npm audit`, and full-history Gitleaks) advisory on pull requests and branch pushes while keeping release-tag/publish gates and current working-tree Gitleaks checks strictly enforced, scoped dev-dependency audits to `main`/scheduled runs, dropped redundant Bandit scanning (covered by CodeQL and Semgrep), enabled inline `# gitleaks:allow` comments, and removed `.coderabbit.yaml`.
- Bound collector queues to their destination, verified workspace identity during key rotation, and checked service readiness before redirecting agents. Restarts respect expiry and replay pacing. The gateway now uses mutual TLS and the native encrypted queue.
- Show newly reported drops for the selected period separately from cumulative collector losses. Migration `0039_collector_losses` records changes from the first heartbeat after upgrade.
- Run image checks alongside tests and combine Git history scans in the required security job. Pull requests skip the container build or broker tests when the affected files cannot change those checks.

### Added
- **Period-Over-Period KPI Deltas & Previous-Period Chart Comparison**: Added `previous_summary` (and day-aligned `previous_daily` series on Spend and Cache) across `get_spend_and_tokens`, `get_cache_efficiency`, `get_weekly_adoption`, `get_seat_utilization`, and `get_deep_insights` (`productivity`, `session_depth`, `latency_reliability`) for the immediately preceding window of equal length, enhanced `KpiCard` with semantic period-over-period delta badges (`—` on zero/missing baselines) across Home, Spend, Cache, Adoption, Reliability, and Productivity, and added a **Compare previous period** dashed overlay toggle with tooltip coverage (`compare_previous_period`) on `SpendTokenBurn` and `CacheEfficiency` daily trend charts.
- **Spend by Provider, Cache by Team/Model & HTTP Status Error Breakdowns**: Added SQL-aggregated `by_provider` to `GET /api/v1/spend` (`AnalyticsRepository.get_spend_and_tokens`), `by_team` and `by_model` to `GET /api/v1/cache` (`AnalyticsRepository.get_cache_efficiency`), and `errors_by_status` to Adoption and Reliability responses (`get_weekly_adoption` and `get_deep_insights`), expanded Demo Workspace seeding (`backend/metis/demo.py`) and CSV report exports (`backend/metis/analytics/exports.py`) for parity, and surfaced `InsightBars` / `DataTable` breakdown sections with tooltip coverage across `SpendTokenBurn`, `CacheEfficiency`, `Reliability`, and `Adoption`.
- **Built-In Model Pricing Catalog & Wildcard Workspace Rules**: Exposed enabled built-in `model_pricing` fallback rules as `catalog_rules` in `GET /api/v1/pricing` (`AnalyticsRepository.get_model_pricing_overview`), added a collapsible **Built-in pricing catalog** `DataTable` with tooltips and one-click **Override** pre-fill in `ModelPricingSettings.tsx`, added validated `%` wildcard pattern support in `workspace_model_pricing` (`ModelPricingRequest`, `matching_rate` with exact-before-wildcard precedence and `_` escaping, and audit-logged CRUD), and updated model right-sizing savings in `AnalyticsRepository.get_deep_insights` to match wildcard rules and fall back to built-in `model_pricing` rates when workspace overrides are absent.
- **Automated Insights for Reliability, MCP, Productivity & Daily/Monthly Adoption**: Added statistical insight engines `compute_reliability_insights`, `compute_mcp_insights`, and `compute_productivity_insights` in `backend/metis/analytics/insights.py` (detecting P95 latency spikes, 429/529 rate-limit bursts, client-version drift, failing/slow MCP servers, poor tool failure-recovery rates, and PR/CI/delivery trends), wired them into `AnalyticsRepository.get_deep_insights` and `/api/v1/deep-insights` (`reliability_insights`, `mcp_insights`, `productivity_insights`), updated `compute_adoption_insights` and `get_weekly_adoption` to generate insights across `day`, `week`, and `month` intervals, and upgraded `Reliability.tsx`, `Mcp.tsx`, `Productivity.tsx`, `reportFindings.ts`, and `AllInsightsPage.tsx` to display backend insights with shared review/dismissal state.
- Added an opt-in PostgreSQL 19 Compose configuration for new installations with a separate data volume. Existing installations keep PostgreSQL 16.
- **Entity Audit Log Filters & Fuller Developer CSV Exports**: Added optional `entity_type` and `entity_id` query parameters to `GET /api/v1/changes` and `AnalyticsRepository.get_audit_logs`, wired `/changes?entity_type=...&entity_id=...` URL state and filter banner with clear/tooltip controls in `ChangesPage.tsx` and `router.ts`, added **View history** links on Developer Detail (`UserDetail.tsx`) and API Key Detail (`ApiKeysSettings.tsx`), and expanded the `developer` report export in `backend/metis/analytics/exports.py` to include `developer-summary.csv`, `developer-models.csv`, `developer-surfaces.csv`, and `developer-tools.csv` alongside `developer-daily.csv`.
- **Actionable Empty States & Report Skeleton Loaders**: Added reusable `ReportSkeleton` and `EmptyState` components (`frontend/src/components/ui/ReportSkeleton.tsx`, `frontend/src/components/ui/EmptyState.tsx`) with `role="status"` accessibility and tooltip coverage (`empty_state_clear_filters`, `empty_state_open_setup`), replaced plain loading text across `HomePage`, `Adoption`, `SeatUtilization`, `SpendTokenBurn`, `CacheEfficiency`, `Productivity`, `Reliability`, `Mcp`, and `InsightSection`, and surfaced contextual empty states with one-click **Clear active filters** or **Open Agent Setup** actions.
- **Per-Table CSV Export & Per-Chart PNG/CSV Download**: Added formula-safe one-click CSV export (`exportFilename`, `exportRows`, `Column.exportValue`/`exportable`, and `table_export_csv` tooltip) to `DataTable` across Spend, Seats, Cache, Adoption, Reliability, MCP, Productivity, and Exporter Metrics tables, and added a lightweight export menu to `ChartCard` (`frontend/src/lib/chartExport.ts`, `chart_export` tooltip) supporting theme-aware light/dark SVG-to-PNG download and underlying series CSV download with unit tests in `frontend/tests/tableChartExport.test.mjs`.
- **Sidebar Quick Theme Toggle & Complete Browser Tab Titles**: Added a compact **System** / **Light** / **Dark** appearance switcher (`SidebarThemeSwitcher` in `frontend/src/components/ThemeSwitcher.tsx`) to the sidebar footer synced via `subscribeColorScheme` with `theme_toggle` tooltip coverage, and unified `document.title` resolution (`frontend/src/lib/pageTitle.ts`) across all drill-down routes (`/models/:model`, `/tools/:tool`, `/clients/:agent/:version`, `/users/:id`, `/keys/:id`, `/health/telemetry/:provider`), `/profile`, and `/settings/*` sections with unit tests in `frontend/tests/pageTitleTheme.test.mjs`.
- **Resilient Local Metis Collector & Service Installers**: Added an optional local OTLP collector (`backend/metis/collector/*`) and `metis collector` CLI (`backend/metis/cli.py`, `init`/`run`/`status`/`pause`/`resume`/`flush`/`diagnostics`/`install-service`/`uninstall-service`) that enforces `metis.ingest.allowlist` privacy filtering in memory before persisting metadata-only batches to an AES-256-GCM encrypted, bounded SQLite WAL disk queue (512 MB / 7-day defaults, 80% buffer warning, configurable eviction), with exponential backoff and jitter, degraded offline mode with rate-limited status logging, auth-error suspension, randomized recovery jitter, live-over-replay prioritization, cached `/v1/agent-config` fallback, macOS `launchd` / Linux `systemd` / Windows Scheduled Task installers (`--collector` on `install-metis.sh` and `GET /setup/install-collector.ps1`), an Enterprise Gateway OTel reference config (`infra/otel-collector/enterprise-gateway.yaml`), and `docs/COLLECTOR.md`.
- **Collector Health Dashboard & Replay Admission Controls (`0038_collectors_and_health`)**: Added the RLS-protected `collectors` registry (`POST /v1/collectors/heartbeat`, `DELETE /api/v1/collectors/{collector_id}`), per-workspace and replay-priority ingest admission limits (`X-Metis-Traffic-Class`), audit logging (`collector.registered`, `collector.removed`), Demo workspace collector seeding, tooltips, a **Delivery Mode** toggle (`Direct` vs `Local Collector`) in `WorkspaceInstallCard`, and the **Collector Health** & ingestion completeness view on **Telemetry Coverage** (`frontend/src/pages/ProviderOverview.tsx`).
- **Header Copy Link & Active Filter Chips**: Added a **Copy link** button next to export/refresh in `frontend/src/App.tsx` (with accessible `"Copied"` confirmation state via `buildShareUrl`) and dismissible active filter chips for selected **Providers**, **Teams**, and custom date ranges with a one-click **Clear filters** action (`frontend/src/lib/headerFilters.ts`), backed by tooltip entries in `frontend/src/lib/tooltips.ts` and unit tests in `frontend/tests/headerFilters.test.mjs`.
- **Multi-Currency ECB Display Options**: Expanded `display_currency` preferences beyond `auto`/`USD`/`AUD` to support `EUR`, `GBP`, `CAD`, `NZD`, `SGD`, and `JPY` using cached daily ECB cross-rates (`backend/metis/analytics/exchange_rates.py`, `GET/PUT /api/v1/settings` with audit logging), updated `frontend/src/lib/money.ts`, `AppSettingsPage`, fallback banners, and tooltips while keeping storage and CSV exports in USD.
- **Bulk License Reclamation**: Added `is_licensed` support to `PATCH /api/v1/seats/bulk` (`BulkDeveloperUpdateRequest` and `AnalyticsRepository.update_developer_seats`, enforcing hosted seat limits and recording `account.bulk_updated` audit diffs) and exposed a **License status** selector (`Keep current` / `Reclaim licenses` / `Mark licensed`) with tooltips in `DeveloperBulkEdit`.
- **Anonymous Opt-Out Product Telemetry (`0035_instance_usage_telemetry`)**: Added backend-only anonymous adoption milestones (`instance_installed`, `first_ingest_key_created`, `first_live_telemetry_received`, `first_report_imported`) and a multi-replica-safe `daily_heartbeat` sent to PostHog with `$process_person_profile: false` and `$geoip_disable: true`, strict exclusion of demo workspaces and PII/content/keys, `DO_NOT_TRACK=1` / `CI` / `METIS_TELEMETRY_ENABLED` overrides, a one-time dismissible notice banner, **Application Settings → Workspace** toggle + live **Preview Payload** modal, audit logging (`telemetry.updated`), and documentation in `docs/TELEMETRY.md`.

### Fixed
- API collection generation now uses the current checkout even when a shared Python environment points at another worktree.
- Keep generated Bruno and Postman files under `api/collections` when committing from a linked Git worktree. Removed duplicate exports from the repository root.
- **OpenRouter Report Import Attribution & Validation (`0040_report_imports_openrouter`)**: Fixed `SOURCE_AGENTS["openrouter"]` in `backend/metis/analytics/report_imports.py` to attribute to `"openrouter"` instead of `"opencode"` and reconciled existing `(source='openrouter', agent_type='opencode')` rows in `provider_report_values`, returned sanitized row/field validation errors (plus optional CSV support) from `POST /api/v1/report-import/{dataset}`, added `GET` / `DELETE /api/v1/report-import/{dataset}` with `report.deleted` audit logging, and surfaced row-level errors and an imported batches manager in `ReportImportSettings` / `ImportedReports`.
- **Workspace Seat Cost & Dormancy Defaults (`0037_worker_seat_default_cost`)**: Applied workspace `default_seat_cost_usd` consistently when no provider subscription or custom override applies across `_effective_seat_fee_select`, `get_user_detail` / `update_user_profile` fallbacks, CSV roster imports (`import_roster`), and telemetry seat auto-discovery (`IngestWorker._write_seats`), and defaulted omitted `dormant_days` on `GET /api/v1/seats` and `GET /api/v1/users/{user_identifier}` to the workspace `default_dormant_days` preference.
- **Setup & Pricing Partition Scan Elimination (`0036_unpriced_partial_index`)**: Switched `GET /api/v1/setup` (`observed_agents`) from scanning `api_events` partitions to querying `daily_user_stats` (indexed by `(org_id, agent_type, day DESC)` with RLS and Live/Demo parity), and added partial covering index `idx_api_events_org_unpriced` on `api_events` so `GET /api/v1/pricing` (`AnalyticsRepository.get_model_pricing_overview`) resolves `unpriced_models` without scanning priced `api_events` rows.
- **Usage Telemetry JSONB Decoding, Transport Hardening & Query Consolidation**: Decoded `milestones_sent` JSONB strings returned by `asyncpg` in `_format_state_row` to prevent repeat milestone database writes on hourly ticks, required `https://` for non-empty `METIS_TELEMETRY_ENDPOINT`, disabled environment proxy/netrc lookup and HTTP redirects (`trust_env=False`, `follow_redirects=False`) in `UsageTelemetryClient._post_event`, and consolidated per-org aggregate queries inside `tenant_connection` into a single SQL CTE.
- Increased the HTTP idle timeout to 61 seconds in Docker and documented development commands to reduce connection closures during periodic OTLP exports.

### Security
- **Password Session Generation KDF**: Derived password-backed dashboard session generations in `backend/metis/auth.py` with cached `PBKDF2-HMAC-SHA256` (`600,000` iterations) instead of fast HMAC-SHA256 (existing password-login sessions will need to sign in once after upgrade).
- **Hardened SPA Static File Resolution**: Updated `_resolve_spa_file` in `backend/metis/main.py` to traverse directory entries directly under `static_dir` without passing untrusted request paths into filesystem path expressions.

---

## [0.6.0] - 2026-12-08

### Added
- Review findings across reports in Overview → All Insights. Mark findings done individually or in bulk and restore reviewed findings from the same view.
- Remove the read-only Demo workspace from your browser’s workspace list and restore it from Profile.
- Add a workspace-scoped tool-event drill-down from tool, developer, Adoption, and MCP reports, plus a metadata-only Prompt Captures export in the server-driven report catalog.
- Include the project license and dependency notices in container builds, and link official images to the exact commit used to build them.
- **Shared Table Pagination & Unified Feed Components**: Added shared `TablePagination` (`25` default with `25 / 50 / 100` selector, `Page X of Y`, auto-hidden on single-page tables ≤ 25 rows), `useServerPagination` hook, and `CaptureFeedCard` components, upgraded `DataTable` with client-side and controlled server-side pagination/search/sorting plus keyboard row activation, and migrated Developer Detail (`Tool Usage & Accept Rates`, `Prompt & Capture Profile`, `Recent Activity Log`), Workspace Changes, and Prompt Captures onto them.
- **Provider-Level Subscription Seat Pricing**: Moved per-seat subscription configuration out of per-developer editing into **Settings → Analytics** (`workspace_provider_subscriptions` via Alembic `0023_provider_subscriptions`). Workspaces can set monthly or annual per-seat fees per provider (e.g., Google Pro, Claude Team, OpenAI Codex) with an `"Include all models from this provider in subscription"` toggle, automatically calculate each developer's monthly seat fee across subscribed providers on Seat Utilization and Developer Detail, optionally set or clear per-seat overrides (including in bulk edit), include `total_monthly_seat_spend_usd` in `seat-summary.csv`, and audit every change.
- **Observability, AWS Operations & Community Templates**:
  - Added configurable `LOG_FORMAT` (`text` | `json`, including Uvicorn loggers) structured logging and opt-in `METRICS_ENABLED` Prometheus `/metrics` exposition on edge (loopback and authenticated operator sessions) and the standalone worker health port (`127.0.0.1:8001/metrics`).
  - Added `licensed_seats` count to `/api/v1/billing/status`, `public_signup_enabled` to `/api/v1/auth/status`, UI revocation controls, owner-gated billing/member RBAC actions, and Stripe checkout return banners in `WorkspaceAccessSettings`, and workspace-scoped rendering in `SystemHealth`.
  - Hardened `infra/terraform/environments/aws-saas`: added `aws_lb_listener_rule.agent_config` (`GET /v1/agent-config`) and 3-CIDR chunking for `ingest` ALB rules, wired `operator_emails`, `ingest_key_cache_ttl_seconds`, `log_format`, `metrics_enabled`, `max_workspaces_per_user`, `max_pending_invitations_per_workspace`, and maintenance retention variables into ECS tasks, added `lifecycle { ignore_changes = [desired_count] }` on autoscaled ECS services, `metis_image` precondition on `worker`, RDS `copy_tags_to_snapshot` + `postgresql` CloudWatch log exports, and expanded CloudWatch alarms (`alb_5xx`, `rds_cpu_high`, `rds_free_storage_low`, `rds_freeable_memory_low`, `rds_connections_high`, `edge_unhealthy_hosts`, `worker_running_tasks_low`, and `db_maintenance_failed_invocations`).
  - Added `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `.github/PULL_REQUEST_TEMPLATE.md`, CI version-sync, Caddyfile validation, and Docker Compose validation checks, and linked Git worktree support in `.github/security/scan-secrets.py`.
- **Prompt Intelligence, Insights & Cross-Section Progressive UI**: Added opt-in prompt analytics (`backend/metis/analytics/content_analysis.py`, `compute_content_capture_insights`, and SQL-aggregated `AnalyticsRepository.get_content_captures`) unlocking workflow intent classification, code/trace context rates, repeat/retry prompt friction, privacy-safe credential-pattern hygiene alerts, and session-level API cost/token correlation. Upgraded `/captures` with charts, Top Correlated Sessions, Top Prompting Developers, and full-text payload search, while progressively surfacing Prompt Intelligence highlights on Home and per-developer Prompt & Capture Profiles on Developer Detail in `full_capture` workspaces without altering `privacy_first` views.
- Workspace owners can permanently delete an additional workspace from Application Settings after confirming its slug.
- Added an all-provider telemetry overview with signal coverage, registered metrics, receiver observations, and links to each adapter. Provider details now show request and token coverage by client surface.
- Added charts and CSV exports for every supported exporter metric family, receiver diagnostics on the provider pages, and separate MCP exporter call totals.
- Added Codex trace timing and client diagnostics, Copilot engagement and VS Code visible-progress timing, Gemini resource and tool-phase metrics, and OpenCode idle-session summaries.
- Fixed standards-compliant OTLP JSON trace IDs so trace measurements and retry deduplication work for JSON exporters.
- Added an indigo shield-and-arrow favicon for Metis browser tabs.
- Added daily API activity and request latency charts, exporter timing and coverage comparisons, and charts for tool recovery, first-use retention, reported reasoning, and session cache reuse. Reliability exports include daily counts and latency percentiles.
- Productivity shows daily tool activity and lines of code in separate charts.
- Added provider telemetry coverage and freshness, same-tool recovery, client-version latency, multi-model session share, and net cache savings to Insights and report exports.
- Added first-use retention, session cache comparisons, and richer Codex, Copilot, Gemini, Antigravity, OpenCode, and MCP telemetry.
- Added workspace report imports for provider billing and credits, provider adoption, pull requests, and production deployment outcomes.
- Expanded Insights with exported turn and streaming timings, agent-run activity, retry counts, MCP connections, productivity signals, and separate Codex turn-cost estimates. OpenCode setup now exports reasoning separately.
- **Interactive Entity Drill-Downs (`/tools/:tool`, `/models/:model`, `/clients/:agent/:version`)**:
  - Added tenant-scoped drill-down endpoints (`GET /api/v1/tools/{tool_name}`, `GET /api/v1/models/{model_name}`, `GET /api/v1/clients/{agent_type}/{client_version}`) with unit tests in `backend/tests/test_drilldowns.py`.
  - Made rows clickable on **Top Tool Calls & Accept Rates** (`/adoption`), **Tool Latency & Error Hotspots** (`/mcp`), **Pricing Coverage by Model**, **Reasoning / Thinking Token Split**, and **Model Right-Sizing Candidates** (`/spend`), and **Model Latency and API Errors** & **Client Versions** (`/reliability`), drilling into dedicated KPI, time-series chart, and developer-breakdown pages with full URL routing and tooltips.
- **User Profile Page (`/profile`, `GET/PATCH /api/v1/auth/me`, `POST /api/v1/auth/logout-all`)**:
  - Added a clickable account/profile block in the sidebar footer grouping the signed-in user's name/avatar and **Sign out** button together, cleanly separated from the `Zero-proxy OTLP/HTTP` / `Privacy allowlist active` status footer below.
  - Added `/profile` displaying real account details (editable display name for named accounts with audit logging, email & verification badge, sign-in provider, account creation date, last sign-in timestamp), workspace memberships & roles, active session count & expiry, and **Sign out** / **Sign out all sessions** actions, with unit tests in `backend/tests/test_profile.py`.
- **Named Accounts, Google/OIDC SSO & Multi-Tenant Workspaces (`0014_accounts_workspaces_rls`)**:
  - Added `users`, `org_memberships` (`owner`/`admin`/`viewer`), `workspace_invitations`, `oidc_auth_states`, and `org_subscriptions` tables, plus PostgreSQL Row-Level Security (`metis.tenant_id`) on tenant-scoped tables.
  - Added standards-compliant OIDC / Google SSO login (`AUTH_MODE=oidc` or `hybrid`) with PKCE (`S256`), single-use `state`/`nonce`, optional `OIDC_ALLOWED_DOMAINS`, and revocable named sessions.
  - Added multi-tenant workspace routing, workspace creation/deletion, team invitations, and member RBAC management (`/api/v1/workspaces/*`) with audit logging, a frontend Google Sign-In button, Workspace Switcher, `?invite=` link acceptance, and a Workspace Members & Invitations panel in Application Settings.
- **Optional Hosted Cloud Flags & Stripe Billing (`backend/metis/cloud/billing.py`)**:
  - Added independent `PUBLIC_SIGNUP_ENABLED` and `BILLING_ENABLED` flags (both `false` by default so self-hosted deployments require zero Stripe credentials or plan limits).
  - Added optional Stripe Checkout, Customer Portal, HMAC-verified webhook sync (`/api/v1/billing/*`), and a Hosted Plan & Billing panel in Application Settings when `BILLING_ENABLED=true`.
- **Open-Source Release Packaging & Community Docs**:
  - Updated `.github/workflows/ci.yml` to publish semver-tagged (`vX.Y.Z`, `latest`) GHCR images on release tags alongside attested `sha-<commit>` digests.
  - Added `CONTRIBUTING.md`, GitHub Issue templates, and Upgrading & Backups documentation in `README.md`.

### Changed
- Show reporting agents first in Telemetry Coverage, honor the selected dates, and keep receiver diagnostics and the metric reference available on demand. Link provider installs to Agent Setup while retaining supported per-agent options.
- Use **Metis** as the dashboard product name.
- Load the Reliability overview before exporter timing and show close cache-hit ratios on a focused axis.
- Fit four Productivity metrics in a desktop row and show available session and delivery data.
- **Adoption Page Layout**: Restored **Adoption Insights** directly beneath the top 4 KPI tiles on `/adoption`, reunited **Adoption Maturity Cohorts** with **Team Cohort Distribution**, and grouped the page into a consistent flow (KPIs → Insights → Usage Trends → Activity Patterns → Maturity Cohorts → First-Use Retention → Tool Usage).
- **License Updated to `AGPL-3.0-only`**: Replaced `Apache-2.0` with the official GNU Affero General Public License v3.0 in `LICENSE`, package manifests (`backend/pyproject.toml`, `frontend/package.json`), and documentation.
- **PostgreSQL Performance Indexes (`0021_perf_indexes`) & IaC Engine Tuning**: Added composite indexes on `content_captures (org_id, user_identifier, occurred_at DESC)`, `content_captures (org_id, agent_type, occurred_at DESC)`, and `tool_events (org_id, user_identifier, occurred_at DESC)`, and codified PostgreSQL 16 engine tuning (`work_mem`, `random_page_cost`, `effective_io_concurrency`, `checkpoint_completion_target`, tuned `autovacuum` scale factors, slow-query logging, and idle-in-transaction timeouts) across `docker-compose.yml`, `infra/terraform/environments/local`, and AWS RDS Terraform (`gp3` storage + Performance Insights).
- **Workspace-Synced Unified Installer (`GET /v1/agent-config`) & Simplified Setup UI**: Running `bash ./install-metis.sh` now authenticates once via `/v1/agent-config`, automatically configures all enabled local agents (`claude_code`, `gemini_cli`/Antigravity, `codex`, `github_copilot`, `opencode`, `cline`) with the workspace's `privacy_mode`, prunes disabled agents, and supports a single API-key-free `bash ./install-metis.sh --uninstall`. Updated `/setup` Step 3 and onboarding to present a single unified `WorkspaceInstallCard` (keeping cloud dashboard cards and optional per-agent manual details tucked cleanly below).
- **Developer Table Ellipsis**: Updated `DeveloperLink` across all analytics and detail tables to render developer names and email addresses slightly smaller (`11px`) on a single line with ellipsis truncation and hover tooltips instead of wrapping mid-address.
- **Domain-Split Redpanda Topics & Batch Envelopes**: Split the single `metis.otlp.events` stream into domain-specific topics (`metis.usage.events` for API/tool/seat events, `metis.metrics.points` for high-volume metrics, `metis.content.captures` for isolated opt-in captures, and `metis.ingest.dlq` for unified DLQ metadata) and replaced per-item Kafka records with UTF-8 JSON v2 batch envelopes (`compression_type="gzip"` at the Kafka batch layer) grouped by `(topic, org_id)`.
- **Unified Edge + Stream DLQ & Specific Rejection Reasons**: Published HTTP edge OTLP rejection metadata (`otlp.logs`, `otlp.metrics`, `otlp.traces`) to `metis.ingest.dlq` alongside consumer quarantine events, introduced privacy-safe specific rejection error classes (`UnsupportedContentEncodingError`, `InvalidGzipPayloadError`, `InvalidEventTimestampError`), and surfaced Edge vs. Stream badges and topic config on `/system`.
- **Configurable Workspace Privacy Mode & Content Capture Pipeline (`0020_content_captures`)**: Added per-workspace `privacy_mode` (`privacy_first` default vs. `full_capture`) and `content_retention_days` (1–90 days) selectable during onboarding and in Workspace Settings, routing opt-in prompt/response/tool-argument payloads through `metis.content.captures` into `content_captures` with `GET/DELETE /api/v1/content-captures`, `--capture-content` installer support, a direct `Download install-metis.sh` button, and a unified **Prompt Captures** (`/captures`) view + sidebar status indicator.
- **Adoption Group By in Header**: Moved the Daily / Weekly / Monthly **Group by** selector from the Adoption page heading into the top header filter bar alongside Providers, Teams, and Date Range when viewing `/adoption`.
- **Currency Rate Notice**: Removed the persistent "Approximate AUD · ECB rate" banner from every page and moved the active ECB rate date into Application Settings under Display Currency (keeping only the fallback warning if the rate is unavailable).
- **User-Level Appearance Setting**: Moved the Light / Dark / System theme control out of the top header and Application Settings into the **Profile** page (`/profile`), keeping appearance strictly per-user rather than workspace-wide.
- **Unified Header Filters**: Replaced the full-width provider pill ribbon with a compact **Providers** multi-select dropdown in the header, grouped with the Teams and Date Range filters (`Providers → Teams → Date Range`), and removed the duplicate provider chip filter from the Home page. Supports choosing one or more providers or **All Providers**, a one-click Reset, and green/amber telemetry status dots.
- Standardized chart legends with matching series markers, clear left and right axis labels, and keys for the activity heatmap and cohort distribution.
- Split Application Settings into Preferences, Workspace, Analytics, Data Imports, and Data Exports tabs.
- Separated workspace creation from member and invitation management in Application Settings.
- Moved demo selection to the sidebar workspace menu and limited sample provisioning to installations with demo mode enabled.
- Removed unused frontend exports and unused backend state identified by Knip, Vulture, and Ruff.
- Moved the Adoption Maturity Cohorts tiles directly below the Adoption summary metrics.
- **Spend Model Cost Tables & Adoption Granularity Label**: Stacked **Reasoning / Thinking Token Split** and **Model Right-Sizing Candidates** full-width in `ModelCosts.tsx` to eliminate horizontal table scrolling on `/spend`, and added an explicit **Group by** label to the Daily/Weekly/Monthly bucket toggle on `/adoption` to distinguish it from the global header date range picker.
- **Sidebar Information Architecture**: Reordered **Insights** (`Adoption → Seat Utilisation → Spend → Cache Efficiency → Productivity → Reliability → MCP`) and **Admin** (`Agent Setup → API Keys → Application Settings → Instance Health`) into logical usage-to-tooling and setup-to-operations flows.
- **Agent Setup Page Flow (`/setup`)**: Updated the heading to **Agent Setup** and organized the page into three uniformly framed, full-width step cards (**Step 1 of 3: Choose Coding Agents & Providers**, **Step 2 of 3: Create or Manage Ingest API Keys**, **Step 3 of 3: Install Telemetry (Local or MDM)**).

### Fixed
- Keep one Prompt & Capture Profile when changing filters or paging on Developer Detail.
- Give the dashboard a shared refresh control, compact report exports, clearer workspace and Health navigation, and a home page focused on agent activity. Make content-capture labels explicit.
- Load Reliability exporter timing faster and align metric cards, insights, and charts across the dashboard. Give the correlated capture tables their own rows and simplify developer table headers.
- Clarify that workspace admins can opt in to capture prompts, responses, and tool arguments. The default collects usage metadata.
- Update the container's Debian OpenSSL packages and enforce the image scan on the exact registry digest before publishing a release.
- Refresh frontend and backend dependencies and lockfiles.
- Isolate Copilot and Cline telemetry credentials to their launchers, and emit valid Copilot managed telemetry settings.
- Keep pipeline and dead-letter metrics for surviving workspaces when another workspace is deleted during a flush.
- Show deployment-wide health totals to instance operators and keep workspace health scoped to the selected workspace.
- Resume open Stripe Checkout sessions after the configured price changes.
- Keep workspace deletion blocked until Stripe resolves the pending checkout. Match expiry events to the original session or attempt, and return owners to the workspace that started checkout.
- Serialize managed installer config updates so overlapping runs preserve the original settings for uninstall.
- Show captures discarded under workspace privacy or retention policy in System Health separately from duplicate telemetry.
- Serialize workspace deletion with Stripe checkout reservations, reconcile overlapping webhook deliveries, and let owners cancel pending checkout from Workspace Settings.
- Enforce capture retention when processing delayed telemetry and serving reports. Keep installer settings restorable after an interrupted update.
- Run the broker topic-recreation regression in CI with Redpanda and PostgreSQL.
- Release failed or expired Stripe Checkout reservations after confirmation. Match expiration events to their own attempts so delayed deliveries preserve newer checkouts.
- Allow password viewers to export Demo reports, and accept only valid HTTPS avatar URLs from OIDC.
- Give new MDM configuration directories their configured group permissions, keep installer state private, and handle null telemetry settings during install and uninstall.
- Preserve custom Stripe entitlements through payment recovery and reuse checkout reservations when a Stripe response fails.
- Let signed-in users manage their profiles without a workspace membership, authorize workspace deletion against the target, and allow demo report exports.
- Include the full Changes export within report limits, attribute capture correlations by developer and provider, and use provider-specific activity in seat reports.
- Keep legacy capture credential scans and redaction off the request event loop. Correct OTLP provider, token, duration, and replay counts for mixed and retried batches.
- Restore installer-managed settings during uninstall while preserving other telemetry configuration. Keep Copilot service identity out of the global shell environment.
- Start shared Compose workers before the edge and wait for a healthy edge before proxy startup. Keep AWS OTLP listener conditions within the per-rule limit.
- Improve keyboard navigation on mobile, reset failed reports on drill-down navigation, and validate retention and date inputs.
- **Shared deployment startup and HTTP rollups**. Database initialization creates the default workspace before workers start. Deleting a workspace with buffered HTTP samples preserves the instance totals and other workspaces' metrics.
- **Stream replay and rollout**. Bind replay ledgers to immutable broker topic IDs, support worker-first ECS deployment, release revoked partition state, and clear the retention-gap alarm after quiet periods. Cancelled reports no longer count as HTTP errors, and Settings navigation remains usable when a section fails.
- **Pipeline and dashboard reliability**. Bound redaction work on long capture fields, alert when unread broker offsets become unavailable, verify database access in ingest readiness, preserve fractional cache TTL metrics, and let users recover from a failed dashboard page load.
- **Telemetry persistence and startup**: Preserve repeated log and scalar metric records within the same OTLP export while deduplicating retries. Validate broker batches before enqueueing them, skip broker encoding for the in-memory queue, and wait for migrations on a fresh local Terraform deployment.
- **Ingest bursts and worker writes**: Share simultaneous lookups for the same ingest key and bound the number of distinct pending lookups. Batch seat discovery and daily rollup writes, avoid taking billing locks for existing seats, and let ingest writers share pricing locks.
- **Dashboard performance**: Load report pages on demand, cancel superseded report requests at the browser and API, and move capture prompt analysis off the API event loop.
- **Data-Flow Reliability, Deduplication & Readiness Fixes**:
  - Encoded Redpanda JSON v2 batch envelopes with compact UTF-8 (`ensure_ascii=False`), enforced a 32 KB UTF-8 byte cap per capture field, and failed closed (`413` / `StreamRecordTooLargeError`) when a single normalized record exceeds `_MAX_STREAM_BATCH_BYTES` so the edge never acknowledges items the worker would quarantine.
  - Share field validation between edge and worker, report OTLP rejections in source-record units, and reuse encoded items when constructing broker batches. Keep valid siblings and accept printable tool display names.
  - Include exporter resource identity and instrumentation scope when deduplicating retried scalar metric points so data from separate sources stays distinct.
  - Normalize captured text for PostgreSQL and let the worker quarantine records that return a definite encoding error.
  - Use process liveness for hosted task replacement. Monitor authenticated ingest, dashboard readiness, and worker commit progress separately. Expose per-partition lag and a drain estimate while the backlog is shrinking.
  - Fixed `/healthz` in streaming mode to require ingest broker readiness (`503` when Redpanda is down), exposed authenticated-ingest readiness on `/readyz/ingest` when `INGEST_KEY_CACHE_TTL_SECONDS=0`, added bounded shutdown-interruptible flush retries and dropped-item counters (`metis_memory_flush_failures_total`, `metis_memory_dropped_items_total`) to the `memory` backend, and gave `metis` sole ownership of schema/partition management in local Compose and local Terraform.
- **Whole-App Audit Fixes (Backend, Frontend & Infra)**:
  - Preserved custom/enterprise Stripe subscription plans and seat limits in `stripe_webhook` when an active/trialing subscription uses an unrecognized non-empty `price_id`, removed a duplicate rate-limit check on `GET /v1/agent-config`, fixed `UserDetail` weekly active-hour slicing in positive-UTC timezones (`weekly_since_day`), and aligned team filtering/grouping in tool, model, and client-version drill-downs to `COALESCE(s.team_name, e.team_name, 'Unassigned')`.
  - Null-guarded redacted `source_topic`, `source_partition`, and `source_offset` fields in `SystemHealth` (`PlatformDlqEvent`) for non-operator SaaS admins, synced self-role/removal updates in `WorkspaceAccessSettings` / `App.tsx`, and fixed `popstate` canonical live URL parsing in `App.tsx`.
  - Guarded zero-denominator calculations and empty states in `Reliability`, `CacheEfficiency`, `ExporterMetricsTable`, and `UserDetail` (`"—"` instead of `0%`), scoped `InsightsPanel` `localStorage` dismissals by workspace slug, and improved accessibility and localization formatting across `OnboardingModal`, `ModelPricingSettings`, `ModelDetail`, `ToolDetail`, `ClientVersionDetail`, `ApiKeysSettings`, and `SetupPage`.
  - Included `frontend/public/` in `.dockerignore` so `favicon.png` ships in Docker builds, forwarded `BILLING_ENABLED` to `metis-worker` in `docker-compose.yml` and AWS ECS `common_env`, added `RETENTION_DAYS` to AWS ECS `common_env`, updated `alb_subnet_ids` description, and added `init = true` to `docker_container.metis_worker` in local Terraform.
- **Horizontal Bar Chart Category Labels**: Upgraded the shared `InsightBars` component with dynamic row-based height, configurable label width, and separate axis/tooltip formatters, and migrated the remaining horizontal bar charts (`Spend by Model` on Developer Detail, `Known Spend by Model` on Spend, `Team Seat Utilization` on Seats, and `Prompt Intent Breakdown` on Prompt Captures) onto `InsightBars` so category labels are never skipped (`interval={0}`).
- **Readiness Audit & Hardening Fixes**:
  - Moved outbound Stripe API requests out of open PostgreSQL transactions in Checkout and webhook handlers, cleared stale `checkout_attempt` locks if Stripe Checkout creation fails, added stale webhook ordering guards, returned HTTP `402` on `SeatLimitExceededError`, and exempted demo roster seeding (`enforce_seat_limit=False`) so `METIS_DEMO_MODE=true` works with `BILLING_ENABLED=true`.
  - Added standalone `build` configuration and `OPERATOR_EMAILS`, `MAX_WORKSPACES_PER_USER`, `MAX_PENDING_INVITATIONS_PER_WORKSPACE`, `LOG_FORMAT`, `METRICS_ENABLED` env pass-through in `docker-compose.yml`, updated `.env.example` topic variables, added `init = true` and `healthcheck` to `metis_edge` in `infra/terraform/environments/local/main.tf`, and fixed the default branch reference (`main`) and Code of Conduct link in `CONTRIBUTING.md`.
- **Audit Bug Fixes (Backend & Frontend)**:
  - Fixed `/api/v1/setup` returning empty `keys: []` for OIDC/hybrid admins by checking `request.state.dashboard_role == "admin"` instead of `get_current_actor(request) == "admin"`.
  - Guarded `AnalyticsRepository.update_user_profile`'s fallback `INSERT ... ON CONFLICT DO UPDATE` so partial updates cannot overwrite existing seat fields on concurrent inserts, aligned `import_roster` `custom_seat_cost_override` tracking, computed provider-subscription seat fees for un-materialized users in `get_user_detail`, kept `get_user_events` `total` accurate on out-of-range offsets, and recorded workspace audit logs inside the primary transaction (`workspaces.py`).
  - Fixed invalid TOML syntax in the Codex `config.toml` managed-config download and setup snippet templates (`headers` closing quote/brace).
  - Added server-side sorting (`sort_by`/`sort_dir`), offset pagination (`limit`/`offset`), `FIELD_LABELS` fixes, and `Unlimited`/`None` diff badges on Workspace Changes (`/changes`) and Captured Payloads (`/captures`), cleared stale captures and reset `CaptureFeedCard` state on `UserDetail` scope switches, fixed `TablePagination` out-of-range row bounds, reset unconfigured provider forms in `ProviderSubscriptionPricing`, surfaced OIDC/invite errors in `App.tsx`, and eliminated the Vite CSS `:interest-source` warning.
  - Prevented unrelated setup reloads (such as creating or revoking an API key) from overwriting unsaved agent toggles on Agent Setup (`/setup`).
  - Cleared stale activity rows and aligned pagination bounds during filter transitions in `UserActivityTable`.
  - Guarded zero-token cache hit / thinking ratio KPIs on Home and Model Detail to display `—` instead of `0%` / `0.0%`.
  - Prevented cleared numeric inputs in Application Settings from submitting `0` by treating empty numeric values as invalid until filled.
  - Exposed `loading` / `refreshing` state from `useAnalyticsData` and wired visual refresh feedback into Instance Health (`/system`).
  - Clarified Seat Utilization tooltips so current-standing metrics (`Active 7d/30d`, `Dormant`, `Reclaimable Spend`, `Status`, `Last Seen`) are distinguished from windowed usage columns.
- **Antigravity (AGY) Hook Content Capture**: Wired workspace `capture_content` into `metis-agy-config.json` and `metis-agy-hook.py` (`UserPromptSubmit`, `PostInvocation`, and `PostToolUse` tool arguments) when `full_capture` is active while continuing to drop all prompt/response/tool payloads locally in `privacy_first` mode.
- **OpenCode Prompt Capture (`capturePromptInLogs` & OTLP Body Fallback)**: Wired `--capture-content` in `install-metis.sh` into `@devtheops/opencode-plugin-otel`'s `"capturePromptInLogs"` plugin option, added `"input.value"` / `"output.value"` attribute support, and stopped `_extract_content_capture()` from falling back to literal event-name log bodies such as `"user_prompt"`.
- Aligned paired Reliability and MCP chart cards and plots, and matched comparison chart styling to the dashboard.
- Date filters, dashboard analytics, and CSV exports use the workspace time zone, including daylight-saving day boundaries.
- Kept repricing consistent with partially retained history, estimated cache opportunities with model-specific rates across the filtered workspace, and preserved separate tool timing series.
- Halted ingestion on a confirmed broker offset rewind before it can silently skip new telemetry.
- Preserved Copilot request, tool, cache, reasoning, and error telemetry, and surfaced attributed exporter timings and token counters separately from individual requests.
- Measured Antigravity model invocation time with paired lifecycle hooks using only timing and correlation metadata.
- Scoped pricing rules to each workspace and provider. Historical recalculation now preserves reported costs, updates subscription and pricing coverage, and uses the same rates as live ingest.
- Clarified measured and estimated active time, corrected tool averages with missing durations, and showed timing coverage, isolated spend points, implicit-cache coverage, and tool activity when code-output data is unavailable.
- Based model rightsizing on single-model sessions and configured alternative rates.
- Made drill-down links visible and keyboard-accessible in Adoption, Spend, Reliability, and MCP, and preserved report filters when opening a detail link directly.
- Bound shared dashboard queries to the authorized workspace and rejected unscoped tenant queries under the dashboard database role.
- Required browser-bound OIDC sign-in, verified issuer-specific identity, and explicit approval for the first default workspace owner.
- Protected workspace ownership changes and reset in-flight reporting and settings state on workspace switches.
- Made Stripe checkout retry-safe per workspace and reconciled webhook deliveries against current subscription state.
- Wired optional OIDC and Stripe settings into AWS and tied versioned images and upgrade instructions to an exact release.

### Security
- Keep local credential files and PostgreSQL backups out of Git and restrict the Docker build context to required source files.
- **Access logs and workspace isolation**. Respect disabled Uvicorn access logs, strip queries from enabled access logs, protect ambiguous capture credential fields, and keep workspace HTTP metrics separate from instance totals.
- **Capture credential redaction and purge**. Scrub credential fields in nested JSON, camel-case keys, and header pairs. Purging a workspace also invalidates captures already waiting in the ingest pipeline.
- **Capture credential detection**: Preserve ordinary prose and valid JSON during redaction, recognize additional credential formats, and count affected captures across prompts, responses, and tool arguments before text is truncated (migration `0028_capture_hygiene_flag`).
- **Full Content Capture Credential Redaction & Opt-Out Gate (`0026_worker_privacy_mode_read`)**:
  - Unified credential detection for ingest metadata and captures. Redact opt-in content before truncation and redact recognized credentials when serving older capture rows.
  - Migration `0027_capture_policy_generation` makes capture writes atomic with changes to workspace privacy settings. Queued captures from earlier opt-ins are discarded after a workspace turns capture off and back on.
- **Edge Telemetry RLS, Auth Profile, & Caddy Routing Hardening (`0025_edge_obs_rls_pruning`)**:
  - Granted `INSERT, UPDATE` on `otlp_schema_observations` to `metis_edge_runtime` and updated `metis_tenant_isolation` RLS policies on `genai_metric_points` and `otlp_schema_observations` to permit `metis.control_plane = 'on'` pruning during scheduled partition maintenance (`0025_edge_obs_rls_pruning`).
  - Wrapped `GET /api/v1/auth/me` and `PATCH /api/v1/auth/me` in `control_connection`, scoping profile-update audit logs to the user's matching or primary workspace membership (`metis.tenant_id`) and skipping workspace audit logging when a user has no memberships rather than falling back to `default_org_id`.
  - Checked `MAX_WORKSPACES_PER_USER > 0` during OIDC first-login workspace auto-provisioning when `PUBLIC_SIGNUP_ENABLED=true`.
  - Added an explicit `@blocked_public_internal` (`respond 404` for `/api/v1/billing/webhook` and `/v1/*`) handler in `Caddyfile` before `@dashboard` so unapproved IPs or methods cannot fall through when `METIS_DASHBOARD_CIDRS="0.0.0.0/0 ::/0"`.
- **Multi-Tenant, Billing, RLS, & Proxy Hardening**:
  - Enforced `PUBLIC_SIGNUP_ENABLED` policy gating and `MAX_WORKSPACES_PER_USER` quotas on workspace creation, duplicate/pending invitation caps (`MAX_PENDING_INVITATIONS_PER_WORKSPACE`), and `DELETE /api/v1/workspaces/invitations/{invitation_id}` revocation with audit logging.
  - Added per-IP and global sliding-window rate limiting to `GET /api/v1/auth/oidc/start` and `POST /api/v1/billing/webhook` (enforced in `DashboardSecurityMiddleware` before buffering the webhook body), restricted Stripe Checkout and Customer Portal sessions to workspace `owner` accounts in OIDC/hybrid mode, restricted paid Stripe webhook upgrades to `active`/`trialing` statuses, and enforced `seat_limit` with per-org PostgreSQL advisory transaction locks (`pg_advisory_xact_lock`) across roster imports, profile updates, and worker seat discovery (`0022_worker_subscription_read`) when `BILLING_ENABLED=true`.
  - Enabled PostgreSQL Row-Level Security (`0024_rls_and_maintenance_hardening`) on platform telemetry tables (`platform_auth_events`, `platform_http_hourly`, `platform_pipeline_hourly`, `platform_dlq_events`, `platform_instance_snapshots`), added a `metis.control_plane` RLS policy clause for scheduled `PartitionManager.drop_expired_partitions` pruning on `content_captures` and `platform_*` tables under non-superuser database owners while keeping `FORCE ROW LEVEL SECURITY` fail-closed, and wrapped `PlatformTelemetryCollector` writes in `control_connection(..., transaction=True)`.
  - Scoped `/api/v1/system/health` (`scope: "workspace"` vs. `"instance"`, skipping `platform_instance_snapshots` and redacting DLQ broker coordinates for non-operators) and `/metrics` behind `_is_operator_health_context` / `OPERATOR_EMAILS` (with loopback `/metrics` exemption in `shared` mode), and pruned expired `oidc_auth_states` and `workspace_invitations` during maintenance.
  - Added `@stripe_webhook` IP allowlisting (`METIS_STRIPE_WEBHOOK_CIDRS`) and `@agent_config` (`GET /v1/agent-config`) routing to `Caddyfile` / `docker-compose.caddy.yml`, documented dual-stack `0.0.0.0/0 ::/0` public OIDC access, multi-replica `INGEST_KEY_CACHE_TTL_SECONDS=0`, WAF rate limiting, and GitHub Private Vulnerability Reporting in `docs/SECURITY.md`, raised CI `trivy config` to `HIGH,CRITICAL`, and added `caddy validate` in CI.

---

## [0.5.0] - 2026-11-29

### Security
- **Production Security Hardening**:
  - Bound local Docker Compose services to loopback; shared deployments now require HTTPS, authenticated sessions, separate least-privilege PostgreSQL runtime roles, and authenticated, signed broker traffic.
  - Added revocable dashboard sessions, an optional read-only `viewer` role, sign-in throttling, `X-Metis-CSRF: 1` CSRF protection, security headers, and tighter request/upload limits.
  - Added expiration for newly issued ingest keys, stricter telemetry metadata constraints, reduced stored login metadata, and automated retention enforcement for operational and audit records.
  - Added a verifiable installer download and protected credential-bearing configuration writes and backups.
  - Pinned build inputs and added secret, static, dependency, container image, infrastructure, and passive web security checks to CI, with SBOMs and provenance for released images.

### Changed
- Authenticated dashboard API writes require the `X-Metis-CSRF: 1` header; existing dashboard sessions must sign in again.
- The shared Caddy topology uses separate runtime database credentials and an external TLS/SASL broker. Existing local broker volumes require a supported stepwise upgrade before using the new image.

### Fixed
- Limited concurrent ingest-key database lookups to preserve capacity for the dashboard and keep cached checks responsive.
- Bounded the time spent recording authentication telemetry so it cannot stall sign-in or sign-out.

---

## [0.4.0] - 2026-11-29

### Added
- **Durable Streaming Ingest & Infrastructure as Code**:
  - Added Redpanda/Kafka durable streaming ingest (`backend/metis/ingest/stream.py`, `backend/metis/worker_main.py`) with `acks="all"`, org-partitioned idempotent publishing, manual offset commits, and a privacy-safe Dead-Letter Queue (`metis.otlp.dlq`).
  - Added transactional stream replay tracking (`0009_stream_replay_tracking`, `ingest_stream_offsets`), rebalance-safe per-partition consumer commits, single-record binary-split quarantine, OTLP `DELTA` metric temporality enforcement, bounded publish deadlines, split `/livez`/`/readyz/*`/`/healthz` probes, and a CI failure-recovery job.
  - Added Terraform IaC configurations for local Docker and production AWS ECS Fargate + RDS + Redpanda Cloud deployments (`infra/terraform/`), plus Bruno and Postman API collections.
- **Instance Health (Self-Observability)**:
  - Added the **Instance Health** section (`/system`, `0010_platform_telemetry`, `backend/metis/platform_telemetry.py`) with HTTP/bandwidth/latency/pipeline telemetry, interactive DLQ triage, admin login history, PostgreSQL storage breakdown, automated health insights, and Demo Workspace parity.
- **Reporting, Bulk Management & Localization**:
  - Added daily, weekly, and monthly views on Adoption reports, bulk developer team/seat-fee editing with batch audit entries, combined multi-report CSV downloads in Application Settings, and automatic/manual USD & AUD display currency conversion.
  - Added `i18next` / `react-i18next` internationalization with `en-US`, `en-AU`, and `en-GB` catalogs and a persisted `locale` setting (`auto` derived from timezone or manual override).

### Changed
- Refined dark-mode elevation hierarchy, borders, and table legibility (`frontend/src/index.css`, `DataTable.tsx`), and unified `InsightsPanel` and section headers across all pages.
- Improved Home empty state setup actions, split Spend by Team and Developer Spend into full-width responsive tables, standardized Settings layout, and added DST-aware timezone abbreviations.

### Fixed
- Deferred DLQ publishing of malformed records until transient DB errors are ruled out, returned HTTP `503` on broker unavailability, hardened rebalance generation guards, tightened DB quarantine classification, and wired `PlatformTelemetryCollector` into the standalone worker.

---

## [0.3.0] - 2026-11-28

### Added
- **Automated Insights, Forecasting & Deep Analytics**:
  - Added deterministic statistical insights, 7-day spend forecasting, z-score anomaly detection, concentration metrics, and efficiency benchmarks (`backend/metis/analytics/insights.py`) surfaced in a collapsible, table-based **InsightsPanel** with per-row review/dismiss state.
  - Added dedicated **Productivity**, **MCP**, and **Reliability** views under Insights covering lines of code, commits, PRs, MCP server analytics, session depth distribution, 7×24 Activity Cadence Heatmap, and adoption maturity cohorts.
  - Added reasoning/thinking token tracking (`0006_reasoning_tokens`), model right-sizing savings estimates, P50/P95/P99 latency percentiles, rate-limit reliability tracking, tool error/latency hotspots, and IT client version drift.
- **Dark Mode & Shared UI Kit**:
  - Added full OS-aware Light/Dark mode theming (`ThemeToggle`, CSS `light-dark()` tokens, `useChartTheme()`) and reusable `AlertBanner`, `ChartCard`, and `SelectableCard` UI primitives.
- **Application Settings & Localization (`/settings`)**:
  - Added persisted per-workspace settings (`0007_app_settings`, `GET/PUT /api/v1/settings`) for IANA display timezone, date/time format, week start day, appearance, and analytics defaults (default date range, dormancy threshold, cache target, default seat cost).
- **Pricing Coverage & Data Integrity**:
  - Distinguished reported, estimated, historical, and unavailable request pricing in USD; enforced PostgreSQL tenant references, non-negative counts/costs, idempotent retry deduplication, and atomic default-partition row migration.

### Fixed
- Aligned relative and custom date ranges to identical UTC calendar boundaries, respected workspace week-start settings, fixed Codex installer TOML brace escaping, and locked the desktop sidebar to viewport height.

### Security
- Omitted raw ingest keys and payload details from startup and OTLP parser error logs.

---

## [0.2.0] - 2026-11-28

### Added
- **Multi-Agent OTLP Support**:
  - Extended the OTLP receiver, privacy allowlist, and schema (`0002`–`0004`) to support 8 coding agents: Claude Code, OpenAI Codex, Gemini CLI, OpenRouter, GitHub Copilot, OpenCode, Cursor, and Cline, plus a 1-line shell installer script.
  - Added **Provider Detail & OTLP Signal Inspector** (`backend/metis/ingest/providers.py`, `ProviderDetail.tsx`) with live signal counts and a canary dry-run privacy test runner.
- **In-App Changes (Workspace Audit Log)**:
  - Added the `audit_logs` table (`0005_audit_logs`), `GET /api/v1/changes`, automatic audit recording for seat/team/cost/provider/API-key mutations, and the **Changes** page in the sidebar underneath **Home**.
- **Analytics UX, Multi-Filtering & Routing**:
  - Added Home overview, onboarding modal, per-user detail profiles with inline editing, API key usage telemetry & management, isolated Demo Workspace switcher, sortable/searchable `DataTable`, and native Popover tooltips (`InfoTooltip`).
  - Added History API URL routing with query-synced global filters, mobile slide-over navigation drawer, grouped sidebar navigation (**Overview**, **Insights**, **Admin**), multi-select Provider and Team filters, and a relative + custom Date Range picker.

### Fixed
- Updated the VS Code GitHub Copilot installer to write OTLP settings directly into VS Code User `settings.json`.

---

## [0.1.0] - 2026-11-27

### Added
- Initial Phase 1 MVP: zero-proxy OTLP/HTTP (`http/protobuf`, `http/json`, `gzip`) receiver for Claude Code telemetry.
- Strict server-side privacy allowlist stripping prompts, responses, code, and tool arguments in memory.
- PostgreSQL 16 schema with automatic monthly table partitioning (`0001_initial_schema`).
- Core analytics views: Seat Utilization, Spend & Token Burn, Prompt Cache Efficiency, Weekly Adoption Trends, and Setup & Settings, with CSV exports.
- Optional password authentication (`AUTH_MODE=password`), write-only ingest key enforcement, and sliding-window ingest rate limiting.
- Automatic Demo Mode seeding (`METIS_DEMO_MODE=true`), GitHub Actions CI workflow, and Caddy reverse-proxy TLS configuration.

### Fixed
- Resolved Alembic logging configuration overriding application log handlers on startup.
