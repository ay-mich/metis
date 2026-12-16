# Deploying Metis

Metis separates the dashboard and OTLP edge from the broker worker in streamed deployments. Configure the browser access boundary, distinct database and Kafka logins, and broker retention before exposing a shared installation.

For direct Uvicorn deployments, use `--no-access-log --no-proxy-headers --timeout-keep-alive 61`. Metis records grouped HTTP metrics and validates forwarding headers from explicitly trusted proxies.

CI blocks image secret findings and checks fixable high and critical advisories in Metis before publishing its image. It reports advisories in the pinned Compose service images separately. Before rolling out a shared Compose installation, run `.github/security/scan-images.sh` with `METIS_ENFORCE_IMAGE_POLICY=all` and the intended release image in `METIS_IMAGE_UNDER_TEST`, then resolve any vendor findings that would block the rollout.

## Local Terraform

Use [the local configuration](environments/local) for loopback development on a single machine.

```bash
docker build -t metis-app:latest .
cd infra/terraform/environments/local
terraform init
terraform validate
terraform plan
```

Apply the reviewed plan to bring up the edge at `http://localhost:8000`. PostgreSQL and the dev broker stay on the Docker network. Use `enable_console = true` for a loopback-only Redpanda Console at `http://localhost:8080`. Use `docker exec metis-redpanda rpk` for local broker administration.

Before updating an existing Redpanda volume, back it up and follow the vendor's supported feature-release upgrade path. The previous default was Redpanda 24.3 and the new default is 26.3. Upgrade one feature release at a time with the latest patch in each release. Set `redpanda_image` for Terraform or `REDPANDA_IMAGE` for Compose to the reviewed tag and digest for each step. Keep the same named volume and check broker health, topics, and consumer lag between steps. [Redpanda upgrade documentation](https://docs.redpanda.com/streaming/current/upgrade/rolling-upgrade/)

## Shared HTTPS with Caddy

Use [the Caddy overlay](../../docker-compose.caddy.yml) on a trusted Docker host with an external SASL/TLS Kafka broker. Restrict firewall ingress to the networks you intend to serve and set `METIS_DASHBOARD_CIDRS` to the approved dashboard source CIDRs separated by spaces (or `"0.0.0.0/0 ::/0"` only when `AUTH_MODE=oidc` is enabled for public dual-stack SSO access). The Caddyfile restricts dashboard requests at the proxy, allows OTLP POSTs on the three ingest routes and key-authenticated `GET /v1/agent-config` installer sync, and restricts `POST /api/v1/billing/webhook` to `METIS_STRIPE_WEBHOOK_CIDRS` (defaulting to `127.0.0.1/32` when billing is disabled). When forwarding from an upstream network, preserve the real source at the firewall and proxy. Caddy uses its direct peer's address for the allowlist. The app trusts forwarding headers from Caddy's configured address on a dedicated bridge.

Provision the external broker topics, edge and worker logins, and database roles first. Use the procedure in [Database roles and maintenance](../../docs/SECURITY.md). The owner password is the PostgreSQL bootstrap credential. Set separate `METIS_EDGE_DATABASE_URL` and `METIS_WORKER_DATABASE_URL` values for the restricted application roles. Keep the privileged admin DSNs out of the application containers. Render the Compose model with `config --quiet` to avoid printing credential values.

Use the `metis-shared` project consistently to select its separate volume. On a fresh installation, start only PostgreSQL and build the application, then run migrations against the new database.

```bash
docker compose -p metis-shared up -d postgres
docker compose -p metis-shared build metis
docker compose -p metis-shared run --rm metis-db-admin
docker compose -f docker-compose.yml -f docker-compose.caddy.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.caddy.yml up -d
```

The shared overlay starts the worker after PostgreSQL, the edge after the worker is healthy, and Caddy after the edge is healthy. Provision broker topics and run the migration command before starting either runtime.

Use the same project to run daily maintenance from a trusted scheduler with `MAINTENANCE_DATABASE_URL` supplied to the one-shot command.

```bash
docker compose -p metis-shared run --rm --no-deps metis-db-admin python -m metis.db_admin maintain
```

Supply the strong `ADMIN_PASSWORD` and `SESSION_SECRET`, the shared `METIS_STREAM_SIGNING_SECRET`, plus the independent edge and worker Kafka principal credentials shown in [the environment example](../../.env.example). Configure `METIS_CADDY_SUBNET` and `METIS_CADDY_ADDRESS` together if the default subnet overlaps an existing network. Back up any previous shared project and decide how to migrate its database and broker data before switching project names or ingest endpoints.

## AWS shared workspace

[The AWS configuration](environments/aws-saas) deploys an ECS edge and worker, private encrypted RDS (with snapshot tag propagation and PostgreSQL CloudWatch log exports), and an internal HTTPS ALB by default. For externally reachable ingest, set `enable_public_ingest` and use public ALB subnets with allowed `ingest_cidrs`. The ALB forwards dashboard traffic from `dashboard_cidrs`, and forwards OTLP POSTs and `GET /v1/agent-config` installer sync from explicitly permitted ingest and dashboard source CIDRs. Existing security groups with unrestricted egress are replaced by the restricted groups in the plan. Review the ALB, database credential, secrets, and ECS changes before applying to an existing environment.

1. Set up a private, versioned S3 state bucket with a scoped state IAM policy. Initialize the encrypted backend with S3 locking. Configure required private subnets, routes, endpoints, their HTTPS destinations, the Kafka endpoint CIDRs and port, the approved dashboard CIDRs, and the security group of the private migration runner in a copy of `terraform.tfvars.example`.
2. Set `enable_application = false` for a **new** environment's first apply. Provision the network and RDS. RDS manages the master password in Secrets Manager. Run `python -m metis.db_admin migrate` from the private migration runner using the new image and the separate migration credentials. The command applies the schema and creates the default workspace so the worker can start before the edge. Schedule the maintenance task there. Set `enable_application = true` for an existing environment whose services must stay deployed.
3. Create independent Kafka principals. Grant the edge producer write rights to the 4 domain topics (`metis.usage.events`, `metis.metrics.points`, `metis.content.captures`, `metis.ingest.dlq`). Give the worker rights to consume the 3 ingest topics with its configured group and publish to `metis.ingest.dlq`. Pre-create the topics and set broker retention, quotas, encryption, and ACLs. Include bootstrap and all advertised broker endpoints in the destination ranges. Both services use SASL over verified TLS.
4. Provision the three JSON Secrets Manager values outside Terraform, using the same region as ECS. Configure their ARNs in Terraform. Scope KMS keys and include the key ARNs if using customer-managed encryption. Force a new ECS deployment after a secret is changed so running tasks read the new value. Confirm each DB URL uses the private DB hostname and ends with `?sslmode=verify-full&sslrootcert=/app/certs/rds-global-bundle.pem`. The Metis image contains the pinned AWS RDS CA bundle.
5. Set a verified `metis_image` digest and enable the application. The workflow publishes and attests a Linux AMD64 image after its scans pass. Match `cpu_architecture` to the image and use a registry accessible by ECS from private subnets, such as private ECR. Add AWS ECR, Secrets Manager, CloudWatch and S3 destinations to the allowlist and configure optional ALB access logs, KMS, and WAF for the deployment. Plan and check the effective task IAM and network rules before applying.

| Secret | JSON keys |
|---|---|
| Edge | `DATABASE_URL`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD`, `SESSION_SECRET`, and the optional keys below |
| Worker | `DATABASE_URL`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` |
| Stream | `METIS_STREAM_SIGNING_SECRET` and `METIS_STREAM_PREVIOUS_SIGNING_SECRET` when the rotation key is enabled |

Store the administrator, session, and stream secrets independently. Rotate the streaming key in phases. First make the new verifier available as the previous key to every consumer, while the old key remains active. Then switch publishers and readers to the new active key and keep the old verifier during the backlog and retention window. Remove the old verifier after all known retained events signed with it have drained.

For password or hybrid login, add `ADMIN_PASSWORD` to the edge secret. For viewer access add `DASHBOARD_VIEWER_PASSWORD` and set `enable_viewer_login`. To enable named sign-in, set `dashboard_auth_mode` to `oidc` or `hybrid`, add `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` to the edge secret, and register `<public_url>/api/v1/auth/oidc/callback` with the identity provider. Set `oidc_bootstrap_owner_email` to the verified identity you approve as the first owner, then clear the setting after bootstrap. Migration `0015` revokes early OIDC sessions. If you tested the unreleased `0014` OIDC flow, confirm the original issuer for those accounts and backfill their `users.provider_issuer` through the migration operator before asking them to sign in again.

Public browser access requires `enable_public_dashboard` and `dashboard_auth_mode = "oidc"`. You can leave `public_signup_enabled` off for an invite-only deployment and bound workspace/invite growth with `max_workspaces_per_user` (default `5`) and `max_pending_invitations_per_workspace` (default `50`). In multi-tenant shared deployments, configure `operator_emails` for instance-operator access to `/system` host/DB metrics and `/metrics` (when `metrics_enabled = true`), and leave `log_format = "json"` (default) for structured CloudWatch log ingestion. For Stripe, set `billing_enabled`, add `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and both Stripe price IDs to the edge secret, and configure `stripe_webhook_cidrs` from Stripe's published IPv4 delivery ranges. Register `<public_url>/api/v1/billing/webhook` for Checkout completion and expiration and for subscription creation, update, and deletion. Supply public ALB subnets and allow the approved outbound identity-provider and Stripe HTTPS destinations in the ECS egress configuration. Keep ALB request logs disabled for OIDC because callback query strings carry credentials.

Each distinct dashboard or ingest CIDR uses one OTLP listener rule. The default AWS quota is 100 non-default rules per Application Load Balancer, including the dashboard, installer, and webhook rules. Check your regional quota before expanding the allowlists.

For multi-replica ECS Edge deployments (`edge_desired_count` / `edge_max_count` > 1 with CPU target-tracking autoscaling and configurable `edge_cpu`/`edge_memory` and `worker_cpu`/`worker_memory`), `ingest_key_cache_ttl_seconds` defaults to `0` so ingest-key revocations take effect immediately across all tasks, and you should attach a regional WAF ACL (`alb_web_acl_arn`) with rate-based rules because Metis's in-app rate limiters are per-task.

To automate daily partition and retention maintenance in AWS, provide `maintenance_secret_arn` (a Secrets Manager JSON secret containing `MAINTENANCE_DATABASE_URL`) when `enable_application = true` to deploy the scheduled EventBridge + ECS Fargate `metis.db_admin maintain` task (`db_maintenance_schedule`, default `cron(15 3 * * ? *)`, configured via `retention_days`, `platform_telemetry_retention_days`, `security_event_retention_days`, and `audit_log_retention_days`) with its own RDS-scoped security group. Baseline CloudWatch alarms (`alb_5xx`, `rds_cpu_high`, `rds_free_storage_low`, `rds_freeable_memory_low`, `rds_connections_high`, `edge_unhealthy_hosts`, `worker_running_tasks_low` when `enable_application = true`, and `db_maintenance_failed_invocations` when maintenance is enabled) are enabled by default (`enable_cloudwatch_alarms = true`) and optionally notify `alarm_sns_topic_arn`.

Hosted task health checks use `/livez` so a shared dependency outage does not restart otherwise responsive tasks. With CloudWatch alarms enabled, `Metis/Pipeline` reports dashboard database readiness, ingest transport and key-lookup readiness, and worker offset sampling. The worker stall alarm uses `worker_backlog_stall_seconds` (default 300). Per-topic and per-partition lag measures the distance from committed offsets to the broker log end. The drain estimate is available while lag is falling and assumes the most recent net drain rate. Use these metrics alongside dead-letter counts to evaluate catch-up and worker sizing.

The worker retention-gap alarm fires when the broker's earliest available offset advances beyond the worker's resume point. The worker logs the partition and offset range and continues draining available records. The CloudWatch alarm clears after quiet periods while worker health retains a record of the incident for the lifetime of that process. Check the database and any retained source exports before attempting recovery.

Apply Alembic migrations through `0034_telemetry_org_locks` before rolling the runtime. For a staged ECS upgrade, keep `metis_image` at the old digest and set `metis_worker_image` to the new digest. Apply, and verify that the worker service is stable on the new task definition revision. Then update `metis_image` to the same digest and remove the worker override. Terraform also waits for the worker service before updating the edge. Legacy capture envelopes are accepted only in an unchanged generation-zero opt-in and their content is sanitized before it reaches PostgreSQL.

Finish rolling all edge tasks to apply the stricter checkout deletion and expiration rules to every request. An older checkout session keeps its original Stripe return URL. Owners can open Workspace Settings in the originating workspace to resolve an outstanding checkout.

Workers require broker topic IDs from Kafka Metadata v10. Existing PostgreSQL checkpoints predate these IDs. For the first worker rollout, verify that the configured broker and topics are the originals, then enable `kafka_adopt_existing_stream_topics` for that stage. Disable it after the worker has started and bound the existing checkpoints. New streams bind automatically.

For a single replacement topic, use a new topic name and update its ACLs to preserve checkpoints on the other topics. For a replacement broker, use a new `kafka_stream_id` and grant the new consumer group access before starting workers. In Compose and local Terraform, set the stream ID and consumer group together. If prior topics are still readable, drain or reconcile them before switching. Rotating the entire stream and group while retaining old topic data can replay those records.

Workspace HTTP history starts after the new edge deploys. Older HTTP aggregates remain instance-wide because their workspace ownership cannot be reconstructed.

```bash
cd infra/terraform/environments/aws-saas
cp backend.hcl.example backend.hcl
cp terraform.tfvars.example terraform.tfvars
# Populate the backend and variable files with your environment's identifiers.
terraform init -backend-config=backend.hcl
terraform validate
terraform plan
```

Consider any credentials held in prior Terraform state versions exposed to authorized state readers. Rotate those values and apply your state-retention and access policy to the old backend and state snapshots.

[Terraform S3 backend](https://developer.hashicorp.com/terraform/language/backend/s3) · [RDS PostgreSQL certificate verification](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html)
