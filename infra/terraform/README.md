# Deploying Metis

Metis separates the dashboard and OTLP edge from the broker worker in streamed deployments. Configure the browser access boundary, distinct database and Kafka logins, and broker retention before exposing a shared installation.

For direct Uvicorn deployments, use `--no-access-log --no-proxy-headers`. Metis records grouped HTTP metrics and validates forwarding headers from explicitly trusted proxies.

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

Use [the Caddy overlay](../../docker-compose.caddy.yml) on a trusted Docker host with an external SASL/TLS Kafka broker. Restrict firewall ingress to the networks you intend to serve and set `METIS_DASHBOARD_CIDRS` to the approved dashboard source CIDRs separated by spaces. The Caddyfile restricts dashboard requests at the proxy and allows OTLP POSTs on the three ingest routes. When forwarding from an upstream network, preserve the real source at the firewall and proxy. Caddy uses its direct peer's address for the allowlist. The app trusts forwarding headers from Caddy's configured address on a dedicated bridge.

Provision the external broker topics, edge and worker logins, and database roles first. Use the procedure in [Database roles and maintenance](../../docs/SECURITY.md). The owner password is the PostgreSQL bootstrap credential. Set separate `METIS_EDGE_DATABASE_URL` and `METIS_WORKER_DATABASE_URL` values for the restricted application roles. Keep the privileged admin DSNs out of the application containers. Render the Compose model with `config --quiet` to avoid printing credential values.

Use the `metis-shared` project consistently to select its separate volume. On a fresh installation, start only PostgreSQL and build the application, then run migrations against the new database.

```bash
docker compose -p metis-shared up -d postgres
docker compose -p metis-shared build metis
docker compose -p metis-shared run --rm metis-db-admin
docker compose -f docker-compose.yml -f docker-compose.caddy.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.caddy.yml up -d
```

Use the same project to run daily maintenance from a trusted scheduler with `MAINTENANCE_DATABASE_URL` supplied to the one-shot command.

```bash
docker compose -p metis-shared run --rm --no-deps metis-db-admin python -m metis.db_admin maintain
```

Supply the strong `ADMIN_PASSWORD` and `SESSION_SECRET`, the shared `METIS_STREAM_SIGNING_SECRET`, plus the independent edge and worker Kafka principal credentials shown in [the environment example](../../.env.example). Configure `METIS_CADDY_SUBNET` and `METIS_CADDY_ADDRESS` together if the default subnet overlaps an existing network. Back up any previous shared project and decide how to migrate its database and broker data before switching project names or ingest endpoints.

## AWS shared workspace

[The AWS configuration](environments/aws-saas) deploys an ECS edge and worker, private encrypted RDS, and an internal HTTPS ALB by default. For externally reachable ingest, set `enable_public_ingest` and use public ALB subnets with allowed `ingest_cidrs`. The ALB forwards dashboard traffic from `dashboard_cidrs` and OTLP POSTs from explicitly permitted ingest and dashboard source CIDRs. Existing security groups with unrestricted egress are replaced by the restricted groups in the plan. Review the ALB, database credential, secrets, and ECS changes before applying to an existing environment.

1. Set up a private, versioned S3 state bucket with a scoped state IAM policy. Initialize the encrypted backend with S3 locking. Configure required private subnets, routes, endpoints, their HTTPS destinations, the Kafka endpoint CIDRs and port, the approved dashboard CIDRs, and the security group of the private migration runner in a copy of `terraform.tfvars.example`.
2. Set `enable_application = false` for a **new** environment's first apply. Provision the network and RDS. RDS manages the master password in Secrets Manager. Reach the database from the private migration runner and apply the schema and database roles using the separate migration credentials. Schedule the maintenance task there. Set `enable_application = true` for an existing environment whose services must stay deployed.
3. Create independent Kafka principals. Grant the edge producer rights only to the events topic. Give the worker rights to consume that topic with its configured group and publish to the DLQ. Pre-create the topics and set broker retention, quotas, encryption, and ACLs. Include bootstrap and all advertised broker endpoints in the destination ranges. Both services use SASL over verified TLS.
4. Provision the three JSON Secrets Manager values outside Terraform, using the same region as ECS. Configure their ARNs in Terraform. Scope KMS keys and include the key ARNs if using customer-managed encryption. Force a new ECS deployment after a secret is changed so running tasks read the new value. Confirm each DB URL uses the private DB hostname and ends with `?sslmode=verify-full&sslrootcert=/app/certs/rds-global-bundle.pem`. The Metis image contains the pinned AWS RDS CA bundle.
5. Set a verified `metis_image` digest and enable the application. The workflow publishes and attests a Linux AMD64 image after its scans pass. Match `cpu_architecture` to the image and use a registry accessible by ECS from private subnets, such as private ECR. Add AWS ECR, Secrets Manager, CloudWatch and S3 destinations to the allowlist and configure optional ALB access logs, KMS, and WAF for the deployment. Plan and check the effective task IAM and network rules before applying.

| Secret | JSON keys |
|---|---|
| Edge | `DATABASE_URL`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD`, `SESSION_SECRET`, and the optional keys below |
| Worker | `DATABASE_URL`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` |
| Stream | `METIS_STREAM_SIGNING_SECRET` and `METIS_STREAM_PREVIOUS_SIGNING_SECRET` when the rotation key is enabled |

Store the administrator, session, and stream secrets independently. Rotate the streaming key in phases. First make the new verifier available as the previous key to every consumer, while the old key remains active. Then switch publishers and readers to the new active key and keep the old verifier during the backlog and retention window. Remove the old verifier after all known retained events signed with it have drained.

For password or hybrid login, add `ADMIN_PASSWORD` to the edge secret. For viewer access add `DASHBOARD_VIEWER_PASSWORD` and set `enable_viewer_login`. To enable named sign-in, set `dashboard_auth_mode` to `oidc` or `hybrid`, add `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` to the edge secret, and register `<public_url>/api/v1/auth/oidc/callback` with the identity provider. Set `oidc_bootstrap_owner_email` to the verified identity you approve as the first owner, then clear the setting after bootstrap. Migration `0015` revokes early OIDC sessions. If you tested the unreleased `0014` OIDC flow, confirm the original issuer for those accounts and backfill their `users.provider_issuer` through the migration operator before asking them to sign in again.

Public browser access requires `enable_public_dashboard` and `dashboard_auth_mode = "oidc"`. You can leave `public_signup_enabled` off for an invite-only deployment. For Stripe, set `billing_enabled`, add `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and both Stripe price IDs to the edge secret, and configure `stripe_webhook_cidrs` from Stripe's published IPv4 delivery ranges. Register `<public_url>/api/v1/billing/webhook` for Checkout completion and subscription creation, update, and deletion. Supply public ALB subnets and allow the approved outbound identity-provider and Stripe HTTPS destinations in the ECS egress configuration. Keep ALB request logs disabled for OIDC because callback query strings carry credentials.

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
