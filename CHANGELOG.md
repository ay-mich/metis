# Changelog

All notable changes to **Metis** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **Pre-1.0 (`0.x.y`)** — Metis is in pre-release development. Breaking changes and new feature milestones increment the **MINOR (`0.X.0`)** version; standalone bug-fix releases increment **PATCH (`0.x.Y`)**.
- **`1.0.0` & MAJOR (`X.0.0`)** — Reserved for an explicit, maintainer-approved stable/public release (and subsequent breaking major releases).
- **Release cadence** — Day-to-day changes accumulate under `## [Unreleased]` and are rolled into a numbered version only when cutting a milestone release.

---

## [Unreleased]

### Fixed
- **Audit Bug Fixes (Backend & Frontend)**:
  - Fixed `/api/v1/setup` returning empty `keys: []` for OIDC/hybrid admins by checking `request.state.dashboard_role == "admin"` instead of `get_current_actor(request) == "admin"`.
  - Guarded `AnalyticsRepository.update_user_profile`'s fallback `INSERT ... ON CONFLICT DO UPDATE` so partial updates cannot overwrite existing seat fields on concurrent inserts.
  - Fixed invalid TOML syntax in the Codex `config.toml` managed-config download and setup snippet templates (`headers` closing quote/brace).
  - Added offset pagination (`limit`/`offset`) and result range footers to the Workspace Changes (`/changes`) and Captured Payloads (`/captures`) views.
  - Prevented unrelated setup reloads (such as creating or revoking an API key) from overwriting unsaved agent toggles on Agent Setup (`/setup`).
  - Cleared stale activity rows and aligned pagination bounds during filter transitions in `UserActivityTable`.
  - Guarded zero-token cache hit / thinking ratio KPIs on Home and Model Detail to display `—` instead of `0%` / `0.0%`.
  - Prevented cleared numeric inputs in Application Settings from submitting `0` by treating empty numeric values as invalid until filled.
  - Exposed `loading` / `refreshing` state from `useAnalyticsData` and wired visual refresh feedback into Instance Health (`/system`).
  - Clarified Seat Utilization tooltips so current-standing metrics (`Active 7d/30d`, `Dormant`, `Reclaimable Spend`, `Status`, `Last Seen`) are distinguished from windowed usage columns.
- **Antigravity (AGY) Hook Content Capture**: Wired workspace `capture_content` into `metis-agy-config.json` and `metis-agy-hook.py` (`UserPromptSubmit`, `PostInvocation`, and `PostToolUse` tool arguments) when `full_capture` is active while continuing to drop all prompt/response/tool payloads locally in `privacy_first` mode.
- **OpenCode Prompt Capture (`capturePromptInLogs` & OTLP Body Fallback)**: Wired `--capture-content` in `install-metis.sh` into `@devtheops/opencode-plugin-otel`'s `"capturePromptInLogs"` plugin option, added `"input.value"` / `"output.value"` attribute support, and stopped `_extract_content_capture()` from falling back to literal event-name log bodies such as `"user_prompt"`.

### Changed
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

### Added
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

### Fixed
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
