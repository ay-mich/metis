# Metis

**Open-source, privacy-first, self-hostable analytics dashboard for AI coding agents** — starting with **Claude Code** (Terminal CLI & Desktop) on Team/Enterprise plans.

- **Zero Proxy**: Native OpenTelemetry (OTLP/HTTP) receiver (`http/protobuf`, `http/json`, `gzip`). Developers keep their normal Anthropic Team login and workflow.
- **Privacy-First**: Strict server-side attribute allowlist strips raw prompts, assistant responses, code, and tool arguments in memory before anything hits PostgreSQL.
- **Opinionated Views**: Seat Utilization (active vs. dormant), Spend & Token Burn, Prompt Cache Efficiency, and Weekly Adoption Trends.
- **Single-Command Deploy**: 2-container `docker compose up` (Python/FastAPI + PostgreSQL 16).

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the full system design, database schema, and roadmap, and [CHANGELOG.md](./CHANGELOG.md) for release history.

---

## Quick Start (Docker Compose)

```bash
cp .env.example .env
docker compose up --build
```

On first boot, Metis runs Alembic migrations, creates monthly PostgreSQL partitions (+2 months ahead + `DEFAULT` partitions), seeds your default organization, and prints your initial `mt_live_...` OTLP ingest key in the logs.

Open the dashboard at **http://localhost:8000**.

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

## License

Apache-2.0 — see [LICENSE](./LICENSE).
