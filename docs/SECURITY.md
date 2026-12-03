# Security and deployment

Metis handles developer identity and usage metadata. Treat analytics, exports, service logs, backups, and administrative interfaces as private workspace data.

## Local and shared deployments

Local Compose publishes the dashboard and OTLP receiver on `127.0.0.1`. Authentication is optional in this mode. When running Uvicorn directly, bind it to loopback and use `--no-proxy-headers --no-access-log`. Metis interprets forwarding headers only from configured `TRUSTED_PROXY_CIDRS` and records grouped HTTP metrics without raw request URLs.

Use `DEPLOYMENT_MODE=shared` for network deployments. Set `AUTH_MODE=password`, an HTTPS `PUBLIC_URL`, a strong `ADMIN_PASSWORD`, and a unique random `SESSION_SECRET`. Supply secrets through the deployment environment or its secret manager. Set `DASHBOARD_VIEWER_PASSWORD` to a distinct strong password if viewers need interactive read-only analytics. Audit history, exports, key administration, diagnostics, and mutations require the administrator role. Passwords are shared role credentials. Where individual attribution or MFA is required, put an identity-aware proxy in front of the dashboard and retain the Metis access controls.

The Caddy overlay permits public OTLP endpoints and restricts dashboard and installer access to `METIS_DASHBOARD_CIDRS`. Set the upstream proxy to replace incoming forwarding headers with verified client information, and keep the application port private. Configure the same split for the AWS load balancer. See [Terraform and shared Compose](../infra/terraform/README.md).

Shared dashboard sessions expire on the server after eight hours by default. Logout revokes the stored session, and credential or signing-secret changes invalidate sessions that depended on the old values. Change shared passwords after changes in team access. Clients performing authenticated dashboard writes must send `X-Metis-CSRF: 1` and retain the session cookie.

Each installation supports one live workspace plus its own demo dataset. Keep separate customer installations and databases until application identity, tenant membership, and database-enforced tenant isolation are available.

## Database privileges and maintenance

Use a schema-owner connection for `MIGRATION_DATABASE_URL` and run migrations as a separate job before starting a shared edge or worker. The first runtime-role migration creates the `metis_edge_runtime` and `metis_worker_runtime` privileges, so its migration user needs database role-creation privileges for that step.

```sh
python -m metis.db_admin migrate
```

Create separate login users in the shared database and grant them the matching role. In `psql`, `\password` prompts for each password without putting it in shell history. Adapt database and login names to your deployment.

```sql
CREATE ROLE metis_edge_app LOGIN;
CREATE ROLE metis_worker_app LOGIN;
GRANT metis_edge_runtime TO metis_edge_app;
GRANT metis_worker_runtime TO metis_worker_app;
\password metis_edge_app
\password metis_worker_app
```

Use the new login credentials in the two runtime `DATABASE_URL` values. Keep shared runtime logins separate from database and schema owners, and restrict `CONNECT` per login if installations share a PostgreSQL cluster. Dedicated worker logins cannot read dashboard sessions or ingest-key hashes. A single-process shared deployment using an embedded worker needs both runtime roles. Use hostname-verified TLS for off-host PostgreSQL.

Set `MAINTENANCE_DATABASE_URL` for a dedicated daily job. The job needs ownership of the managed partitions and delete privileges on the retained tables. The normal shared edge and worker skip schema ownership operations.

```sh
python -m metis.db_admin maintain
```

Review retention before deploying against existing data. Default retention is 90 days for usage and platform telemetry, 30 days for auth and dead-letter metadata, and 365 days for the Changes audit log. Configure `RETENTION_DAYS`, `PLATFORM_TELEMETRY_RETENTION_DAYS`, `SECURITY_EVENT_RETENTION_DAYS`, and `AUDIT_LOG_RETENTION_DAYS` for the maintenance job, and align broker and backup retention. The maintenance job removes expired data. Verify backup restore before upgrading an existing stack.

## Ingest credentials and streaming

- Create keys per exporter or team. Metis displays the credential once, stores its SHA-256 digest, and restricts it to OTLP ingestion. New keys expire after 90 days by default. Replace legacy keys without an expiry and rotate keys issued by versions that printed bootstrap credentials. Inspect retained logs through your approved incident and retention process.
- Use an overlap window for rotation. Provision the new key, update exporters, confirm traffic, then revoke the previous key. The default cross-instance cache window is 10 seconds. Set `INGEST_KEY_CACHE_TTL_SECONDS=0` if each request must check PostgreSQL directly.
- Telemetry identity fields are claims from the authorized exporter. Use per-source keys and `INGEST_LOCK_KEY_TEAM=true` where the key should determine team attribution. Logs, metrics, and traces pass through a default-deny attribute allowlist before records can reach storage.
- Shared streaming requires a private broker, pre-provisioned topics, distinct producer and worker principals, SASL over TLS, and a separate `METIS_STREAM_SIGNING_SECRET`. Drain any unsigned stream backlog before enforcing signatures. For rotation, have consumers accept the retiring key as `METIS_STREAM_PREVIOUS_SIGNING_SECRET` while producers switch to the new key, then remove it after old records have drained. Broker dead-letter records contain failure metadata.
- Download the installer from the trusted dashboard, review it, and compare its checksum using an authenticated source. Run it locally and enter the ingest key at the prompt. Automated rollout should provide the key through its secret manager. Keep the installer and the resulting configurations out of source control.

## Verification and reporting

CI checks source, dependencies, history or changes for secrets, container configuration, built images, and the disposable web deployment. Treat scanner reports as inputs to triage. Check the affected package, deployed version, reachability, and fix. Keep any suppression specific and time-limited. Use an SBOM and provenance to relate release artifacts to scanned commits.

Report suspected vulnerabilities privately through the repository's security reporting feature if available, or contact the workspace or repository maintainers directly. Include the affected version and a brief impact description. Keep credentials, real telemetry, and private data out of reports.
