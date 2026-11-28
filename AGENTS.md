# Metis — Agent Engineering & Maintenance Guide

Standing instructions for AI agents working on the Metis codebase. Follow these rules on every feature, fix, and refactor.

## Quick Feature Checklist

Before considering any feature or change complete, verify:
- [ ] **Data efficiency**: Reused existing endpoints, queries, and state where possible; no N+1 queries or redundant fetches.
- [ ] **Privacy & security**: No prompts, responses, code snippets, tool args, or raw secrets stored, logged, or returned; queries scoped by `org_id`.
- [ ] **UI & tooltips**: New metrics, charts, columns, filters, and controls have tooltips in `frontend/src/lib/tooltips.ts` and reuse shared components.
- [ ] **Audit log**: Any workspace state mutation records an entry via `repo.record_audit_log(...)`.
- [ ] **Tests**: New backend features and bug fixes include unit/regression tests in `backend/tests/`.
- [ ] **Version & changelog**: Meaningful code changes bump all 4 version files and update [CHANGELOG.md](./CHANGELOG.md).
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
- **Live & Demo parity**: New views or metrics must work in both Live Workspace and the isolated Demo dataset (`backend/metis/sim.py`) without ever mixing live and demo data.

---

## 2. Privacy & Security

Metis is privacy-first by design:
- **Never capture, persist, log, or expose** prompts, assistant responses, code snippets, file contents, tool arguments, or raw API keys/secrets. Display only `key_prefix` for API keys.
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
- If you add a major new auditable feature, add a representative sample entry to `seed_demo_audit_logs()` in `backend/metis/sim.py`.
- Add or update tests in `backend/tests/test_audit_logs.py` verifying that the new mutation writes the expected audit entry.

---

## 7. Application Change Log & Semantic Versioning

Every meaningful code change to Metis **must** update the application version and [CHANGELOG.md](./CHANGELOG.md). (Docs-only or `AGENTS.md`-only edits do not require a version bump.)

### Versioning Rules ([SemVer 2.0.0](https://semver.org/))
- **MAJOR (`X.0.0`)**: Breaking API, database schema, or deployment/configuration changes.
- **MINOR (`0.X.0`)**: Significant new features, new UI pages, new API endpoints, or backwards-compatible schema additions.
- **PATCH (`0.0.X`)**: Minor improvements, bug fixes, copy/UI tweaks, dependency updates, or refactors with no new features.

### Files to Keep in Sync on Every Version Bump
Update the version string in **all** of these locations together:
1. `backend/metis/__init__.py` — `__version__ = "X.Y.Z"` (used by `FastAPI(version=...)`, `/api/v1/auth/status`, and `/api/v1/health`)
2. `backend/pyproject.toml` — `version = "X.Y.Z"`
3. `frontend/package.json` — `"version": "X.Y.Z"`
4. `frontend/src/App.tsx` — fallback initial state `useState("X.Y.Z")` for `appVersion`

### Updating `CHANGELOG.md`
Follow [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/):
- Add a new section right below `## [Unreleased]`:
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
