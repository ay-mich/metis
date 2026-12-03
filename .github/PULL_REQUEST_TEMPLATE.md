## Summary

<!-- Describe what this PR changes and why. -->

## Type of Change

- [ ] Bug fix
- [ ] New feature
- [ ] Security / privacy hardening
- [ ] Infrastructure / CI / documentation

## Checklist

- [ ] **Privacy-first preserved**: No prompts, responses, code snippets, tool arguments, or raw secrets are stored, logged, or returned in `privacy_first` mode (`test_otlp_privacy.py` passes).
- [ ] **Tenant & audit hygiene**: Database queries are scoped by `org_id` and state-changing actions record an entry via `repo.record_audit_log(...)`.
- [ ] **UI & tooltips**: New metrics, charts, columns, filters, and controls have entries in `frontend/src/lib/tooltips.ts` and reuse shared UI components.
- [ ] **Tests**: Added or updated unit/regression tests in `backend/tests/` (and `frontend/tests/` where applicable).
- [ ] **Changelog**: Updated `## [Unreleased]` in `CHANGELOG.md` for user-facing changes (without bumping the release version unless cutting a release).
- [ ] **Verification**:
  - `(cd backend && .venv/bin/python -m pytest && .venv/bin/ruff check metis tests migrations)`
  - `(cd frontend && npm test && npm run build)`
