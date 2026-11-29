# Metis Infrastructure as Code (Terraform)

This directory contains production-ready Terraform configurations for deploying the full **Metis** streaming telemetry architecture:

- **Stateless OTLP Edge (`metis`)** — Authenticates ingest keys, strips prompts/code/secrets in memory, and publishes sanitized OTLP event envelopes to Redpanda partitioned by `org_id`.
- **Durable Event Stream (`Redpanda` / Kafka protocol)** — Buffers bursts, survives database maintenance without telemetry loss, and routes failed/malformed batches to a Dead-Letter Queue (`metis.otlp.dlq`).
- **Horizontally-Scaled Ingest Workers (`metis-worker`)** — Kafka consumer group that drains `metis.otlp.events` into PostgreSQL via `COPY`, commits offsets only after DB commit, and routes unrecoverable records to `metis.otlp.dlq`.
- **Relational & Analytics Store (`PostgreSQL 16`)** — Partitioned monthly telemetry tables, accounts/seats, budgets, and audit logs.

---

## Environments

### 1. Local / Self-Hosted Docker (`environments/local`)
Provisions the complete 5-container stack (`postgres`, `redpanda`, `redpanda-console`, `metis`, `metis-worker`), isolated Docker network, and persistent volumes via the `kreuzwerker/docker` provider.

First, build the local Metis image from the repository root, then apply the Terraform stack:

```bash
docker build -t metis-app:latest .

cd infra/terraform/environments/local
terraform init
terraform plan
terraform apply
```

Endpoints after `terraform apply` (bound to `127.0.0.1` by default via `bind_address`):
- **Metis Dashboard & OTLP Edge**: `http://localhost:8000`
- **Redpanda Console (Topics, Lag & DLQ)**: `http://localhost:8080`
- **Redpanda External Kafka Broker**: `localhost:19092`

### 2. Multi-Tenant AWS SaaS (`environments/aws-saas`)
Provisions a production AWS deployment on ECS Fargate + RDS PostgreSQL 16 + Application Load Balancer + Secrets Manager + Redpanda Cloud (or any SASL/SSL Kafka cluster such as Confluent Cloud or AWS MSK):

#### Prerequisites & Production Notes
- **Remote Encrypted State**: Configure a remote S3 backend with encryption (`encrypt = true`) and state locking (DynamoDB or S3 native lockfile) in `versions.tf` before applying in staging or production, because Terraform state contains sensitive values such as RDS credentials and Secrets Manager payloads.
- **Private Subnet Egress**: ECS Fargate tasks run in `private_subnet_ids` without public IPs. Ensure those subnets have outbound routing via a **NAT Gateway** or the required **VPC Interface/Gateway Endpoints** (ECR API/DKR, S3, Secrets Manager, CloudWatch Logs, and your Kafka bootstrap endpoints).
- **Pre-Provisioned Kafka Topics**: `kafka_auto_create_topics` defaults to `false` in `aws-saas`. Pre-create both `metis.otlp.events` and `metis.otlp.dlq` with replication factor **RF >= 3** and partition count **>= your maximum `worker_desired_count`** (so every worker replica can own at least one partition).
- **AWS MSK Authentication**: When using AWS MSK, enable **SASL/SCRAM** (`SASL_SSL` with `SCRAM-SHA-256` or `SCRAM-SHA-512`) — MSK IAM authentication (`AWS_MSK_IAM`) is not supported.

```bash
cd infra/terraform/environments/aws-saas
cp terraform.tfvars.example terraform.tfvars
# Fill in VPC/subnet IDs, ACM cert ARN, container image, and Kafka/Redpanda credentials
export TF_VAR_db_password="..."
export TF_VAR_session_secret="..."
export TF_VAR_admin_password="..."
export TF_VAR_kafka_sasl_username="..."
export TF_VAR_kafka_sasl_password="..."
terraform init
terraform plan
terraform apply
```
