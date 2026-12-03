# Metis — Agent Engineering & Maintenance Guide

Standing instructions for AI agents working on the Metis codebase. Follow these rules on every feature, fix, and refactor.

## Quick Feature Checklist

Before considering any feature or change complete, verify:
- [ ] **Data efficiency**: Reused existing endpoints, queries, and state where possible; no N+1 queries or redundant fetches.
- [ ] **Privacy & security**: In `privacy_first` mode (default), no prompts, responses, code snippets, tool args, or raw secrets stored, logged, or returned; opt-in `full_capture` payloads stay isolated in `metis.content.captures` / `content_captures` and never store/log raw API keys or secrets anywhere; all queries scoped by `org_id`.
- [ ] **UI & tooltips**: New metrics, charts, columns, filters, and controls have tooltips in `frontend/src/lib/tooltips.ts` and reuse shared components.
- [ ] **Audit log**: Any workspace state mutation records an entry via `repo.record_audit_log(...)`.
- [ ] **Tests**: New backend features and bug fixes include unit/regression tests in `backend/tests/`.
- [ ] **Changelog**: Record meaningful changes under `## [Unreleased]` in [CHANGELOG.md](./CHANGELOG.md). Do **not** bump the version numbers unless explicitly asked to cut a release (never bump to `1.0.0` or a new major version without user approval).
- [ ] **Verification**: `pytest`, `ruff`, and `npm run build` all pass cleanly.

---

## 1. Architecture & Data Efficiency

- **Check existing data before adding new queries or endpoints**: Before creating a new API route, SQL query, or frontend `fetch`, inspect `backend/metis/analytics/repository.py`, `backend/metis/analytics/router.py`, and `frontend/src/lib/api.ts`. Reuse or extend existing responses and parent state rather than fetching the same data twice.
- **Aggregate in SQL, avoid N+1**: Push filtering, grouping, and rollups into PostgreSQL (CTEs/joins) instead of per-row Python loops or per-card frontend requests. Avoid `SELECT *` on wide/high-volume telemetry tables.
- **Honor global filters consistently**: Analytics queries and views must respect `org_id`, date range (`days`), `provider` / `agent_type`, and `team` filters uniformly.
- **Single source of truth**: Reuse shared registries instead of duplicating constants or types:
  - Backend providers: `backend/metis/ingest/providers.py`
  - Frontend providers/labels: `frontend/src/lib/agents.ts`
  - Frontend API types & client: `frontend/src/lib/api.ts`
  - Frontend tooltips: `frontend/src/lib/tooltips.ts`
- **Live & Demo parity**: New views or metrics must work in both Live Workspace and the isolated Demo dataset (`backend/metis/demo.py`) without ever mixing live and demo data.

---

## 2. Privacy & Security

Metis is **privacy-first by default**, with an explicit workspace-level onboarding/settings option for **Full Content Capture** (`privacy_mode = "full_capture"`):
- **Default Privacy-First enforcement**: When `privacy_mode == "privacy_first"`, never capture, persist, log, or expose prompts, assistant responses, code snippets, file contents, or tool arguments—drop them in memory at the HTTP edge before Redpanda or PostgreSQL.
- **Strict Content Isolation (`full_capture`)**: Opt-in content payloads are routed solely through `metis.content.captures` into the RLS-protected `content_captures` table (`content_retention_days` 1–90). Never copy prompt/response bodies into `api_events`, `tool_events`, `audit_logs`, `ingest_dlq_events`, or application logs.
- **Secrets & keys**: Never persist, log, or expose raw ingest keys or matched secret values anywhere (including `audit_logs`, `insights`, or regex checks — report booleans/counts only and display only `key_prefix` for API keys).
- **Parameterized queries only**: Never interpolate user-controlled values into SQL strings.
- **Tenant & auth boundaries**: Enforce `org_id` isolation on every query and mutation; validate all request payloads with Pydantic models.
- **Ingest privacy regression**: Any change to OTLP parsing or telemetry ingestion must be verified against `backend/tests/test_otlp_privacy.py`.

---

## 3. UI & UX Standards

- **Tooltips are required on new UI elements**: Every new KPI card, metric, chart, table column, filter, or non-obvious control **must** have an explanatory tooltip:
  1. Register a concise, plain-English entry (1–2 sentences) in `TOOLTIPS` in `frontend/src/lib/tooltips.ts`.
  2. Attach it via `<InfoTooltip tooltipKey="..." />`, `KpiCard` (`tooltipKey`), or `DataTable` (`titleTooltipKey` and `Column.tooltipKey`).
- **Reuse shared UI components**: Use `KpiCard`, `DataTable`, `InfoTooltip`, and existing Tailwind + `lucide-react` styling instead of building one-off cards, tables, or custom tooltip popovers.
- **Handle all UI states**: Implement loading, empty, and error states cleanly. Use `tabular-nums` for numeric figures and keep layouts responsive.
- **Accessibility**: Provide `aria-label` on icon-only buttons, preserve keyboard focus/navigation, and use semantic HTML elements.
- **Strict TypeScript**: Define all API payloads in `frontend/src/lib/api.ts`, avoid `any`, and keep `tsc -b` error-free.

---

## 4. Testing Standards

- **Unit tests for every feature**: Any new backend endpoint, repository method, ingest parser, provider rule, or business logic **must** have unit/integration tests under `backend/tests/` (`pytest` + `pytest-asyncio`).
- **Regression tests for bug fixes**: Every bug fix must add a test that fails without the fix and passes with it.
- **Cover edge cases**: Test empty datasets, zero denominators (e.g., 0 requests / 0 tokens / 0 seats), missing optional fields, filter combinations (`provider`, `team`, `days`), and `org_id` isolation.
- **Fast and deterministic**: Tests must not depend on external network access, wall-clock flakiness, or execution order.

---

## 5. Database & Migrations

- Deliver all schema changes as Alembic migrations in `backend/migrations/versions/` — never rely on manual DDL.
- Keep migrations backwards-compatible where possible; add appropriate indexes for time-range and filtered columns (`org_id`, timestamp/date, `agent_type`, `user_identifier`).

---

## 6. In-App Changes Audit Log (`audit_logs`)

The **Changes** view in the sidebar (underneath **Home**) records workspace-level state changes automatically at runtime. **Whenever you add or modify any state-changing feature in Metis**, wire it into the audit log so no in-app mutation goes unrecorded.

### When to Record an Audit Entry
Any backend route, repository method, or background worker that creates, updates, imports, enables, disables, or deletes workspace state — including:
- Accounts & seats (added, discovered from telemetry, imported via CSV, profile/display name edited, team label changed, licensed/unlicensed toggled)
- Budgets & costs (seat costs, team/org budgets, spend caps, alert thresholds)
- Providers & integrations (coding agent providers added/removed, onboarding state)
- API keys (created, renamed, default team changed, revoked)
- Organization or workspace settings

### How to Record an Audit Entry (Backend)
Call `AnalyticsRepository.record_audit_log(...)` (in `backend/metis/analytics/repository.py`) after the mutation succeeds:

```python
await repo.record_audit_log(
    org_id=org_id,
    actor=get_current_actor(request),  # or "system (telemetry)" / "system" for background jobs
    category="account",                # "account" | "budget" | "provider" | "api_key" | "system"
    action="account.updated",          # "<domain>.<verb>"
    entity_type="seat",                # e.g. "seat", "budget", "provider", "ingest_key", "roster"
    entity_id=user_identifier,         # human-meaningful target identifier
    summary='Updated dev001@acme.dev: team "Core" → "Platform"',
    changes={
        "team_name": {"from": "Core", "to": "Platform"},
    },
)
```

Guidelines:
- **Only log actual changes**: Diff old vs. new values before recording so no-op saves do not spam the log.
- **Structured diffs**: Use `{"field_name": {"from": old_val, "to": new_val}}` in `changes` so the frontend renders before → after badges automatically.
- **Actor attribution**: Use `get_current_actor(request)` from `metis.auth` for user-triggered HTTP endpoints, and `"system (telemetry)"` or `"system"` for automated background actions.
- **Privacy**: Never store prompts, responses, raw API keys, or secrets in `summary` or `changes` (use `key_prefix` for API keys).

### Keeping Frontend, Demo Data & Tests in Sync
- If you add a new `category` or diff field key, register its label/icon in `CATEGORY_META`, `CATEGORY_TABS`, and `FIELD_LABELS` in `frontend/src/pages/ChangesPage.tsx`.
- If you add a major new auditable feature, add a representative sample entry to `_seed_demo_audit_logs()` in `backend/metis/demo.py`.
- Add or update tests in `backend/tests/test_audit_logs.py` verifying that the new mutation writes the expected audit entry.

---

## 7. Application Change Log & Semantic Versioning

Metis is in **pre-1.0 development (`0.x.y`)**. Keep version progression deliberate and slow — **do not cut a new version on every task, fix, or pull request**.

### Default Workflow: Use `## [Unreleased]`
- On every meaningful code change (feature, fix, security improvement, or refactor), add concise, user-facing bullet points under `## [Unreleased]` in [CHANGELOG.md](./CHANGELOG.md) (grouped under `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, or `Security`).
- **Do NOT bump the version files** during normal day-to-day work unless the user explicitly asks to cut a release or bump the version. (Docs-only or `AGENTS.md`-only edits do not need a changelog entry either.)

### Versioning Rules ([SemVer 2.0.0](https://semver.org/)) — When Cutting a Release
Only bump the version when the user asks to cut a release or finalize a cohesive milestone:
- **MAJOR (`1.0.0` / `X.0.0`)**: **Requires explicit user approval.** Never bump to `1.0.0` (or increment the major version) automatically — even for breaking changes while in `0.x.y`.
- **MINOR (`0.X.0`)**: A substantial, cohesive milestone of new features or pre-1.0 breaking changes (batch related work together rather than bumping per feature or per prompt).
- **PATCH (`0.x.Y`)**: A standalone bug-fix or polish release cut after the current version has already been released/tagged.

### Files to Keep in Sync When Bumping a Version
When a release **is** cut, update the version string in **all** of these locations together:
1. `backend/metis/__init__.py` — `__version__ = "X.Y.Z"` (used by `FastAPI(version=...)`, `/api/v1/auth/status`, and `/api/v1/health`)
2. `backend/pyproject.toml` — `version = "X.Y.Z"`
3. `frontend/package.json` — `"version": "X.Y.Z"`
4. `frontend/src/App.tsx` — fallback initial state `useState("X.Y.Z")` for `appVersion`

### Updating `CHANGELOG.md`
Follow [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/):
- During normal work, append entries under `## [Unreleased]`.
- When cutting a release, move the `## [Unreleased]` entries into a dated release section right below it:
  ```markdown
  ## [X.Y.Z] - YYYY-MM-DD

  ### Added
  - ...

  ### Changed
  - ...

  ### Fixed
  - ...
  ```
- Include only the subsections that apply (`Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`).
- Keep entries concise, user-facing, and accurate to the actual diff.

---

## 8. Code Hygiene & Verification

- Keep diffs focused: avoid unrelated refactors, dead code, unused imports, or leftover debug `print`/`console.log` statements.
- Run these checks from the repository root before finishing any code change:

```bash
# Backend tests & lint
(cd backend && .venv/bin/python -m pytest && .venv/bin/ruff check metis tests migrations)

# Frontend typecheck & production build
(cd frontend && npm run build)
```
