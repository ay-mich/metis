# Metis API collections

Both collections are generated from FastAPI's OpenAPI schema. You can also import `http://localhost:8000/openapi.json` directly in Bruno or Postman for basic requests. The repo collections include the local environment, login flow, sample CSV, and synthetic OTLP payloads.

## Open the collection

- **Bruno.** Open the [`bruno`](./bruno) folder as an OpenCollection YAML collection and select the **Local** environment. Put `admin_password` and `ingest_key` in that environment's secret variables when you need them.
- **Postman.** Import [`metis.postman_collection.json`](./metis.postman_collection.json). Set `admin_password` and `ingest_key` as local environment values when you need them. To use the CSV request, set the working directory to `api/collections` or select the [sample roster](./bruno/fixtures/roster.csv) as the multipart `file` field.

The default `base_url` is `http://localhost:8000`. Start with **Health → Process Liveness**. If the instance uses `AUTH_MODE=password`, send **Dashboard Session → Log In** first and keep the client cookie jar enabled. Use the same hostname throughout. Shared sessions require HTTPS, and authenticated dashboard writes include `X-Metis-CSRF: 1`.

## Try the requests

- **Dashboard reads.** Enable the optional query parameters you want to try. `team` and `agent` accept comma-separated values. Use `YYYY-MM-DD` for date filters and enable `start_date` whenever you enable `end_date`. Supported values for `workspace` are `live` and `demo`.
- **Developer requests.** Set `user_identifier` to a developer from **Seat Utilization**, or import the sample roster to use the default `api-collection@example.com`. **Export Report ZIP** returns a downloadable ZIP. To include a developer report, add `developer` to `sections` and supply `developer_id`.
- **Platform observability.** Run **Get System Health** to load platform metrics and recent dead-letter queue events. To update an event on a disposable instance, set `event_id` in **Update Dlq Event Status** to an ID from `dlq_events` and set `status` to `quarantined`, `acknowledged`, or `resolved`.
- **Workspace changes and OTLP ingest.** Use a disposable local instance for these folders. Send **Create Ingest Key**, set `key_id` to the returned UUID, and put the one-time `key` in the local `ingest_key` secret. A key belongs to the workspace where it was created and determines where OTLP events are written. Send any of the three synthetic OTLP requests, then send **Revoke Ingest Key** when finished. The key UUID is also needed for **Ingest Key Details** and **Update Ingest Key**.

Run individual requests or selected folders. A run of the entire collection can change workspace settings, create and revoke keys, and add telemetry. Keep real passwords, ingest keys, cookies, and recorded responses in your local client. The requests include basic HTTP status assertions.

## Refresh after API changes

After changing an API route or pulling new backend code, refresh both collections from the repository root:

```sh
backend/.venv/bin/python api/collections/generate.py
```

The generator reads FastAPI's `app.openapi()` straight from the checkout. It adds and removes requests as routes change and derives paths, query parameters, JSON examples, and success status assertions from the schema. [`examples.py`](./examples.py) contains optional names, documentation, and payload overrides for existing workflows. Generic examples can require a real resource ID or a file before sending.

Commit the generated exports with API changes. CI runs `generate.py --check` and flags stale exports. Keep personal request and environment files outside the generated filenames so the next refresh preserves them.

To refresh and stage generated requests automatically for backend commits, run
`git config --local core.hooksPath .githooks` from the repository root after
setting up the backend virtual environment. If you already use Git hooks,
call `.githooks/pre-commit` from your existing hook instead. The hook skips
partially staged backend changes and stops before overwriting edited exports.
CI still checks all pull requests, including commits from other clients.
