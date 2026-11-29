# Metis API collections

Both collections cover the 36 Metis API operations in FastAPI's OpenAPI schema, including all three OTLP signals and the installer. The running API also serves the raw schema at `http://localhost:8000/openapi.json`.

## Open the collection

- **Bruno.** Open the [`bruno`](./bruno) folder as an OpenCollection YAML collection and select the **Local** environment. Put `admin_password` and `ingest_key` in that environment's secret variables when you need them.
- **Postman.** Import [`metis.postman_collection.json`](./metis.postman_collection.json). Set `admin_password` and `ingest_key` as local environment values when you need them. To use the CSV request, set the working directory to `api/collections` or select the [sample roster](./bruno/fixtures/roster.csv) as the multipart `file` field.

The default `base_url` is `http://localhost:8000`. Start with **Health → Process Liveness**. If the instance uses `AUTH_MODE=password`, send **Dashboard Session → Log In** first and keep the client cookie jar enabled. Use the same hostname throughout so the client can reuse the `metis_session` cookie.

## Try the requests

- **Dashboard reads.** Enable the optional query parameters you want to try. `team` and `agent` accept comma-separated values. Use `YYYY-MM-DD` for date filters and enable `start_date` whenever you enable `end_date`. Set `workspace` to `demo` on an instance that has a seeded demo workspace. Metis falls back to the live workspace if demo data is unavailable.
- **Developer requests.** Set `user_identifier` to a developer from **Seat Utilization**, or import the sample roster to use the default `api-collection@example.com`. **Export Report ZIP** returns a downloadable ZIP. To include a developer report, add `developer` to `sections` and supply `developer_id`.
- **Workspace changes and OTLP ingest.** Use a disposable local instance for these folders. Send **Create Ingest Key**, set `key_id` to the returned UUID, and put the one-time `key` in the local `ingest_key` secret. A key belongs to the workspace where it was created and determines where OTLP events are written. Send any of the three synthetic OTLP requests, then send **Revoke Ingest Key** when finished. The key UUID is also needed for **Ingest Key Details** and **Update Ingest Key**.

Run individual requests or selected folders. A run of the entire collection can change workspace settings, create and revoke keys, and add telemetry. Keep real passwords, ingest keys, cookies, and recorded responses in your local client. The requests include basic HTTP status assertions.

## Refresh after API changes

After you set up the backend virtual environment, run these commands from the repository root:

```sh
backend/.venv/bin/python api/collections/generate.py
backend/.venv/bin/python api/collections/generate.py --check
```

The generator reads FastAPI's `app.openapi()` and checks that every API method and path has an example. Update [`examples.py`](./examples.py) when you add or change a route, sample payload, or request description. The generator excludes the frontend's catch-all page route.
