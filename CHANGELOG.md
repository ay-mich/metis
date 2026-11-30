# Changelog

All notable changes to **Metis** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **Pre-1.0 (`0.x.y`)** — Metis is in pre-release development. Breaking changes and new feature milestones increment the **MINOR (`0.X.0`)** version; standalone bug-fix releases increment **PATCH (`0.x.Y`)**.
- **`1.0.0` & MAJOR (`X.0.0`)** — Reserved for an explicit, maintainer-approved stable/public release (and subsequent breaking major releases).
- **Release cadence** — Day-to-day changes accumulate under `## [Unreleased]` and are rolled into a numbered version only when cutting a milestone release.

---

## [Unreleased]

### Added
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
