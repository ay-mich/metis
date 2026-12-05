# Contributing to Metis

Thank you for your interest in contributing to **Metis**! Metis is an open-source (AGPL-3.0), privacy-first by default analytics dashboard for AI coding agents.

## Core Principles

1. **Privacy first.** The default mode drops prompts, responses, source code, file contents, and tool arguments at ingestion. Workspaces that enable Full Content Capture use the isolated capture pipeline and redact recognized credentials. Keep raw secrets out of logs and persisted data. Run `backend/tests/test_otlp_privacy.py` for ingestion changes.
2. **Full Product in Open Source**: Every analytics capability, account/workspace feature, and security control belongs in the open-source codebase. Optional hosted-cloud hooks (like public sign-up or billing) are strictly off by default.
3. **Database & Security Hygiene**: Deliver schema changes via Alembic migrations in `backend/migrations/versions/`, keep SQL parameterized, and preserve `org_id` tenant boundaries.

## Local Development Setup

### Prerequisites
- Python 3.12+ with [`uv`](https://docs.astral.sh/uv/)
- Node.js 22.12+ with `npm`
- Docker (for disposable PostgreSQL and optional Redpanda)

### Running Locally

```bash
# 1. Start PostgreSQL
docker run --rm -d --name metis-dev-postgres -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=metis -e POSTGRES_PASSWORD=metis -e POSTGRES_DB=metis postgres:16-alpine

# 2. Backend
cd backend
uv sync --extra dev
INGEST_BACKEND=memory uv run uvicorn metis.main:app --reload --port 8000 --no-proxy-headers --no-access-log

# 3. Frontend (in a second terminal)
cd frontend
npm ci
npm run dev
```

## Running Tests & Checks

Before opening a pull request, run:

```bash
# Backend lint & tests
(cd backend && uv run ruff check metis tests migrations && uv run pytest)

# Frontend tests & production build
(cd frontend && npm test && npm run build)
```

To also run PostgreSQL migration, role-separation, and Row-Level Security tests:

```bash
METIS_TEST_DATABASE_URL="postgresql://metis:metis@127.0.0.1:5432/metis" \
  uv run --project backend pytest
```

## Submitting a Pull Request

1. Fork the repository and create a focused branch from `main`.
2. Include unit/regression tests for new features or bug fixes.
3. Add a concise entry under `## [Unreleased]` in [CHANGELOG.md](./CHANGELOG.md) for user-facing changes.
4. Open a Pull Request describing the motivation, changes, and how you verified them.

## Code of Conduct

This project adheres to the [Contributor Covenant Code of Conduct](./CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## Reporting Security Issues

Follow the private reporting instructions in the [security policy](./SECURITY.md).
