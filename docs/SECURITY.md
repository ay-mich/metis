# Security and deployment

Metis handles developer identity and usage metadata—and, only when a workspace explicitly selects **Full Content Capture** during onboarding or in Workspace Settings, short-lived prompt, assistant response, and tool-argument payloads isolated in `content_captures`. Treat analytics, content captures, exports, service logs, backups, and administrative interfaces as private workspace data.

## Local and shared deployments

Local Compose publishes the dashboard and OTLP receiver on `127.0.0.1`. Authentication is optional in this mode. When running Uvicorn directly, bind it to loopback and use `--no-proxy-headers --no-access-log`. Metis interprets forwarding headers only from configured `TRUSTED_PROXY_CIDRS` and records grouped HTTP metrics without raw request URLs.

Use `DEPLOYMENT_MODE=shared` for network deployments, with an HTTPS `PUBLIC_URL` and a unique random `SESSION_SECRET` supplied through the deployment environment or secret manager. Metis supports three `AUTH_MODE` configurations:
- **`password`**: Shared role credentials (`ADMIN_PASSWORD` and optional distinct `DASHBOARD_VIEWER_PASSWORD`). Audit history, exports, key administration, content captures, diagnostics, and workspace mutations require an administrator role (`admin` or `owner`). Where individual attribution is required under `password` mode, front the dashboard with an identity-aware proxy while retaining Metis access controls.
- **`oidc` or `hybrid`**: Named per-user authentication via OpenID Connect / SSO (`OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, plus `OIDC_BOOTSTRAP_OWNER_EMAIL` for initial bootstrap). Users authenticate with state + PKCE verification and hold workspace memberships (`owner`, `admin`, `viewer`) managed through Workspace Settings and expiring workspace invitations.
  - Set `PUBLIC_SIGNUP_ENABLED=false` (default) to restrict workspace creation to existing workspace `owner` or `admin` accounts; set `MAX_WORKSPACES_PER_USER` (default `5`) and `MAX_PENDING_INVITATIONS_PER_WORKSPACE` (default `50`) to bound per-user workspace creation and open invites.
  - Set `BILLING_ENABLED=false` (default) for self-hosted deployments with no Stripe integration or seat-cap enforcement; when `BILLING_ENABLED=true`, only workspace `owner` accounts can initiate Checkout or Customer Portal sessions, and `POST /api/v1/billing/webhook` is rate-limited in-app and restricted by source CIDR at the proxy/ALB.
  - Set `OPERATOR_EMAILS` to a comma-separated list of instance-operator OIDC emails permitted to inspect instance-wide host, database, queue, and telemetry totals on `/system` (`scope: "instance"`) in shared deployments. This list also authorizes operator access to `/metrics` in multi-tenant shared deployments. Other workspaces receive workspace-scoped health status (`scope: "workspace"`) without cross-tenant DB or cluster metrics.

The Caddy overlay permits public OTLP endpoints and key-authenticated installer sync (`GET /v1/agent-config`), restricts Stripe webhook delivery (`POST /api/v1/billing/webhook`) to `METIS_STRIPE_WEBHOOK_CIDRS` (default `127.0.0.1/32`), and restricts dashboard access to `METIS_DASHBOARD_CIDRS` (use `"0.0.0.0/0 ::/0"` only when `AUTH_MODE=oidc` is enabled for public dual-stack browser access). Set the upstream proxy to replace incoming forwarding headers with verified client information, and keep the application port private. Configure the same split for the AWS load balancer. See [Terraform and shared Compose](../infra/terraform/README.md).

For structured observability, set `LOG_FORMAT=json` for JSON log lines across application and Uvicorn loggers (never containing prompts, responses, or raw credentials) and `METRICS_ENABLED=true` to expose Prometheus metrics at `GET /metrics` on edge (for loopback scrapers or authenticated operator requests) and on the standalone worker loopback health port (`127.0.0.1:8001/metrics`).

Shared dashboard sessions expire on the server after eight hours by default. Logout and "Sign out everywhere" (`POST /api/v1/auth/logout-all`) revoke stored sessions, and credential or signing-secret changes invalidate prior sessions. Change shared passwords after changes in team access. Clients performing authenticated dashboard writes must send `X-Metis-CSRF: 1` and retain the session cookie.

Each Metis installation enforces tenant isolation across named workspaces (`organizations`) using `org_memberships` RBAC in the API layer and PostgreSQL Row-Level Security (`ENABLE`/`FORCE ROW LEVEL SECURITY` scoped by `metis.tenant_id`, with `metis.control_plane` gated for scheduled retention pruning on `content_captures` and `platform_*` telemetry tables) on tenant tables, plus an optional isolated read-only demo workspace (`METIS_DEMO_MODE=true`). When hosting untrusted separate organizations on one cluster, pair RLS with strict OIDC/network boundaries and verified backup/key-rotation policies.

## Database privileges and maintenance

Use a schema-owner connection for `MIGRATION_DATABASE_URL` and run migrations as a separate job before starting a shared edge or worker. The first runtime-role migration creates the `metis_edge_runtime` and `metis_worker_runtime` privileges, so its migration user needs database role-creation privileges for that step.

```sh
python -m metis.db_admin migrate
```

This command applies migrations and creates the default workspace if needed. Use the same `DEFAULT_ORG_SLUG` as the runtime services. Initial ingest key registration is handled by the edge.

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

Review retention before deploying against existing data. Default retention is 90 days for usage and platform telemetry, 30 days for auth and dead-letter metadata, 365 days for the Changes audit log, and 14 days (configurable 1–90 days per workspace) for opt-in `content_captures`. Configure `RETENTION_DAYS`, `PLATFORM_TELEMETRY_RETENTION_DAYS`, `SECURITY_EVENT_RETENTION_DAYS`, and `AUDIT_LOG_RETENTION_DAYS` for the maintenance job, and align broker and backup retention. The maintenance job removes expired data. Verify backup restore before upgrading an existing stack.

## Ingest credentials and streaming

- Create keys per exporter or team. Metis displays the credential once, stores its SHA-256 digest, and restricts it to OTLP ingestion. New keys expire after 90 days by default. Replace legacy keys without an expiry and rotate keys issued by versions that printed bootstrap credentials. Inspect retained logs through your approved incident and retention process.
- Use an overlap window for rotation. Provision the new key, update exporters, confirm traffic, then revoke the previous key. The default cross-instance cache window is 10 seconds. For multi-replica edge deployments requiring immediate key revocation across all instances, set `INGEST_KEY_CACHE_TTL_SECONDS=0` so each request validates against PostgreSQL directly. Because Metis's built-in sliding-window rate limiters (`INGEST_*`, `OIDC_START_*`, `BILLING_WEBHOOK_*`) are per-process in-memory limits, pair multi-replica edge deployments with WAF or ALB rate limiting at the network edge.
- Telemetry identity fields are claims from the authorized exporter. Use per-source keys and `INGEST_LOCK_KEY_TEAM=true` where the key should determine team attribution. Logs, metrics, and traces pass through a default-deny attribute allowlist before records reach `metis.usage.events` or `metis.metrics.points`. In `privacy_first` mode (default), prompt, response, and tool-argument attributes are dropped in memory at the edge; in `full_capture` mode, they are routed exclusively to `metis.content.captures` and the RLS-protected `content_captures` table (admin-only inspection & immediate purge via `/api/v1/content-captures`).
- Purging deletes the workspace's stored capture rows and invalidates captures authorized before the purge. Existing broker records and backups expire on their configured retention schedules. Newly authorized captures can still be stored while Full Content Capture is enabled.
- Shared streaming requires a private broker, pre-provisioned domain topics (`metis.usage.events`, `metis.metrics.points`, `metis.content.captures`, `metis.ingest.dlq`), distinct producer and worker principals, SASL over TLS, and a separate `METIS_STREAM_SIGNING_SECRET`. Drain any unsigned stream backlog before enforcing signatures. For rotation, have consumers accept the retiring key as `METIS_STREAM_PREVIOUS_SIGNING_SECRET` while producers switch to the new key, then remove it after old records have drained. Broker dead-letter records contain failure metadata only.
- Download the installer from the trusted dashboard, review it, and compare its checksum using an authenticated source. Run `install-metis.sh` locally and enter the ingest key at the prompt (it syncs workspace agents and privacy mode via `GET /v1/agent-config`; `--uninstall` removes local Metis config without a key). Automated rollout should provide the key through its secret manager. Keep the installer and the resulting configurations out of source control.

## Verification and reporting

CI checks source, dependencies, history or changes for secrets, container configuration, built images, and the disposable web deployment. Treat scanner reports as inputs to triage. Check the affected package, deployed version, reachability, and fix. Keep any suppression specific and time-limited. Use an SBOM and provenance to relate release artifacts to scanned commits.

Report suspected vulnerabilities privately using **GitHub Private Vulnerability Reporting** under the repository's **Security** tab (**Report a vulnerability**), or contact the workspace or repository maintainers directly. Do not open public GitHub issues for security reports. Include the affected version and a brief impact description, and keep credentials, real telemetry, and private data out of reports.
