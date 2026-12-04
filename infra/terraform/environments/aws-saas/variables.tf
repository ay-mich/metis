variable "aws_region" {
  description = "AWS region for Metis SaaS deployment"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Deployment environment label (dev, staging, or prod)"
  type        = string
  default     = "prod"
  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod."
  }
}

variable "vpc_id" {
  description = "Existing VPC ID for ECS Fargate, ALB, and RDS"
  type        = string
}

variable "alb_subnet_ids" {
  description = "Private ALB subnet IDs, or public ALB subnet IDs when any of enable_public_ingest, enable_public_dashboard, or billing_enabled is true"
  type        = list(string)
}

variable "enable_public_ingest" {
  description = "Use an internet-facing ALB for ingest. Dashboard access still requires an approved source CIDR."
  type        = bool
  default     = false
}

variable "enable_public_dashboard" {
  description = "Permit browser access from the internet through named OIDC authentication"
  type        = bool
  default     = false
}

variable "dashboard_auth_mode" {
  description = "Dashboard authentication mode"
  type        = string
  default     = "password"
  validation {
    condition     = contains(["password", "oidc", "hybrid"], var.dashboard_auth_mode)
    error_message = "Choose password, oidc, or hybrid."
  }
}

variable "oidc_issuer_url" {
  type    = string
  default = "https://accounts.google.com"
}

variable "oidc_provider_name" {
  type    = string
  default = "Google"
}

variable "oidc_allowed_domains" {
  type    = string
  default = ""
}

variable "oidc_bootstrap_owner_email" {
  description = "Verified email explicitly permitted to become the default workspace's first owner"
  type        = string
  default     = ""
}

variable "public_signup_enabled" {
  type    = bool
  default = false
}

variable "operator_emails" {
  description = "Comma-separated OIDC emails granted instance-wide /system health and /metrics operator access"
  type        = string
  default     = ""
}

variable "max_workspaces_per_user" {
  description = "Maximum number of workspaces a single user may own"
  type        = number
  default     = 5

  validation {
    condition     = var.max_workspaces_per_user >= 0 && var.max_workspaces_per_user <= 100 && floor(var.max_workspaces_per_user) == var.max_workspaces_per_user
    error_message = "max_workspaces_per_user must be an integer between 0 and 100."
  }
}

variable "max_pending_invitations_per_workspace" {
  description = "Maximum number of open pending invitations allowed per workspace"
  type        = number
  default     = 50

  validation {
    condition     = var.max_pending_invitations_per_workspace >= 1 && var.max_pending_invitations_per_workspace <= 1000 && floor(var.max_pending_invitations_per_workspace) == var.max_pending_invitations_per_workspace
    error_message = "max_pending_invitations_per_workspace must be an integer between 1 and 1000."
  }
}

variable "ingest_key_cache_ttl_seconds" {
  description = "In-memory OTLP ingest key cache TTL in seconds (0 disables caching for immediate cross-replica revocation)"
  type        = number
  default     = 0

  validation {
    condition     = var.ingest_key_cache_ttl_seconds >= 0 && var.ingest_key_cache_ttl_seconds <= 60
    error_message = "ingest_key_cache_ttl_seconds must be between 0 and 60."
  }
}

variable "log_format" {
  description = "Application log format (json or text)"
  type        = string
  default     = "json"

  validation {
    condition     = contains(["text", "json"], var.log_format)
    error_message = "log_format must be either text or json."
  }
}

variable "metrics_enabled" {
  description = "Expose Prometheus /metrics endpoint for loopback and authorized operator requests"
  type        = bool
  default     = false
}

variable "billing_enabled" {
  type    = bool
  default = false
}

variable "stripe_webhook_cidrs" {
  description = "Stripe's published IPv4 webhook delivery ranges"
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for cidr in var.stripe_webhook_cidrs : can(regex("^[0-9.]+/([1-9]|[12][0-9]|3[0-2])$", cidr)) && can(cidrhost(cidr, 0))])
    error_message = "Provide specific IPv4 webhook CIDRs and exclude the global default route."
  }
}

variable "dashboard_cidrs" {
  description = "Specific IPv4 networks permitted to reach the dashboard and its API"
  type        = list(string)
  validation {
    condition = length(var.dashboard_cidrs) > 0 && alltrue([
      for cidr in var.dashboard_cidrs : can(regex("^[0-9.]+/([1-9]|[12][0-9]|3[0-2])$", cidr)) && can(cidrhost(cidr, 0))
    ])
    error_message = "Provide at least one specific IPv4 dashboard CIDR and exclude the global default route."
  }
}

variable "ingest_cidrs" {
  description = "Additional IPv4 networks permitted to send OTLP data to the ALB"
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for cidr in var.ingest_cidrs : can(regex("^[0-9.]+/", cidr)) && can(cidrhost(cidr, 0))])
    error_message = "Ingest sources must be IPv4 CIDRs."
  }
}

variable "database_admin_security_group_id" {
  description = "Existing security group of the private runner that performs DB migrations and maintenance"
  type        = string
  default     = null
}

variable "service_https_egress_cidrs" {
  description = "Specific IPv4 ranges of AWS interface endpoints and approved outbound HTTPS services"
  type        = list(string)
  default     = []
  validation {
    condition = alltrue([
      for cidr in var.service_https_egress_cidrs : can(regex("^[0-9.]+/([1-9]|[12][0-9]|3[0-2])$", cidr)) && can(cidrhost(cidr, 0))
    ])
    error_message = "HTTPS egress must use specific IPv4 CIDRs."
  }
}

variable "service_https_prefix_list_ids" {
  description = "Approved VPC managed prefix lists for HTTPS egress, such as the regional AWS S3 list"
  type        = list(string)
  default     = []
}

variable "private_subnet_ids" {
  description = "Private subnet IDs for ECS tasks and RDS PostgreSQL"
  type        = list(string)
}

variable "metis_image" {
  description = "Scanned Metis container image URI pinned by its SHA-256 registry digest"
  type        = string
  default     = null
  validation {
    condition     = var.metis_image == null || can(regex("@sha256:[0-9a-f]{64}$", var.metis_image))
    error_message = "Metis image references must end in @sha256 and a full lowercase digest."
  }
}

variable "metis_worker_image" {
  description = "Optional worker image digest for a worker-first rollout. Defaults to metis_image."
  type        = string
  default     = null
  validation {
    condition     = var.metis_worker_image == null || can(regex("@sha256:[0-9a-f]{64}$", var.metis_worker_image))
    error_message = "The worker image reference must end in @sha256 and a full lowercase digest."
  }
}

variable "kafka_stream_id" {
  description = "Replay ledger and consumer-group generation. Set a new identifier when replacing broker topics."
  type        = string
  default     = null
  validation {
    condition     = var.kafka_stream_id == null || can(regex("^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$", var.kafka_stream_id))
    error_message = "A stream ID must be 1–64 letters, digits, dots, underscores, or hyphens and start with a letter or digit."
  }
}

variable "kafka_adopt_existing_stream_topics" {
  description = "Allow existing replay checkpoints without topic identities to be bound to the verified original broker."
  type        = bool
  default     = false
}

variable "enable_application" {
  description = "Start application services after provisioning DB roles, schema, Kafka ACLs, and runtime secrets"
  type        = bool
  default     = false
}

variable "public_url" {
  description = "Public HTTPS base URL for Metis SaaS (e.g. https://app.metis.dev)"
  type        = string
  validation {
    condition     = can(regex("^https://[A-Za-z0-9.-]+(:[0-9]+)?/?$", var.public_url))
    error_message = "The base URL must be an HTTPS origin with no path or query."
  }
}

variable "alb_access_logs_bucket" {
  description = "Existing ALB log destination bucket with lifecycle policy and log-delivery permissions"
  type        = string
  default     = null
}

variable "alb_web_acl_arn" {
  description = "Optional existing regional WAF ACL ARN with rules for this traffic profile"
  type        = string
  default     = null
}

variable "logs_kms_key_arn" {
  description = "Optional KMS key ARN with CloudWatch Logs permissions"
  type        = string
  default     = null
}

variable "acm_certificate_arn" {
  description = "ACM TLS certificate ARN attached to the HTTPS ALB listener"
  type        = string
}

variable "edge_desired_count" {
  description = "Number of stateless Metis OTLP Edge + Dashboard ECS tasks"
  type        = number
  default     = 2

  validation {
    condition     = var.edge_desired_count >= 1
    error_message = "edge_desired_count must be at least 1."
  }
}

variable "edge_max_count" {
  description = "Maximum number of Metis Edge ECS tasks for CPU autoscaling"
  type        = number
  default     = 2

  validation {
    condition     = var.edge_max_count >= var.edge_desired_count && floor(var.edge_max_count) == var.edge_max_count
    error_message = "edge_max_count must be an integer >= edge_desired_count."
  }
}

variable "edge_cpu" {
  description = "ECS Fargate CPU units for the Metis Edge task (e.g. 256, 512, 1024, 2048)"
  type        = string
  default     = "512"

  validation {
    condition     = contains(["256", "512", "1024", "2048", "4096", "8192", "16384"], var.edge_cpu)
    error_message = "edge_cpu must be a valid ECS Fargate CPU unit string."
  }
}

variable "edge_memory" {
  description = "ECS Fargate memory (MiB) for the Metis Edge task"
  type        = string
  default     = "1024"

  validation {
    condition     = can(tonumber(var.edge_memory)) && tonumber(var.edge_memory) >= 512
    error_message = "edge_memory must be a numeric MiB string >= 512."
  }
}

variable "worker_desired_count" {
  description = "Number of Metis Redpanda consumer worker ECS tasks"
  type        = number
  default     = 2

  validation {
    condition     = var.worker_desired_count >= 1
    error_message = "worker_desired_count must be at least 1."
  }
}

variable "worker_max_count" {
  description = "Maximum number of Metis Worker ECS tasks for CPU autoscaling"
  type        = number
  default     = 2

  validation {
    condition     = var.worker_max_count >= var.worker_desired_count && floor(var.worker_max_count) == var.worker_max_count
    error_message = "worker_max_count must be an integer >= worker_desired_count."
  }
}

variable "worker_backlog_stall_seconds" {
  description = "Seconds without committed progress on a partition with backlog before the worker stall alarm"
  type        = number
  default     = 300

  validation {
    condition     = var.worker_backlog_stall_seconds >= 60 && floor(var.worker_backlog_stall_seconds) == var.worker_backlog_stall_seconds
    error_message = "worker_backlog_stall_seconds must be a whole number of at least 60 seconds."
  }
}

variable "worker_cpu" {
  description = "ECS Fargate CPU units for the Metis Worker task (e.g. 256, 512, 1024, 2048)"
  type        = string
  default     = "512"

  validation {
    condition     = contains(["256", "512", "1024", "2048", "4096", "8192", "16384"], var.worker_cpu)
    error_message = "worker_cpu must be a valid ECS Fargate CPU unit string."
  }
}

variable "worker_memory" {
  description = "ECS Fargate memory (MiB) for the Metis Worker task"
  type        = string
  default     = "1024"

  validation {
    condition     = can(tonumber(var.worker_memory)) && tonumber(var.worker_memory) >= 512
    error_message = "worker_memory must be a numeric MiB string >= 512."
  }
}

variable "cpu_architecture" {
  description = "ECS Fargate CPU architecture (X86_64 or ARM64; must match container image architecture)"
  type        = string
  default     = "X86_64"

  validation {
    condition     = contains(["X86_64", "ARM64"], var.cpu_architecture)
    error_message = "cpu_architecture must be either X86_64 or ARM64."
  }
}

variable "db_instance_class" {
  description = "RDS PostgreSQL 16 instance class"
  type        = string
  default     = "db.t4g.medium"
}

variable "db_username" {
  description = "RDS master username"
  type        = string
  default     = "metis"
}

variable "edge_secret_arn" {
  description = "Existing Secrets Manager JSON ARN for the dashboard, edge DB login and producer login"
  type        = string
  default     = null
}

variable "worker_secret_arn" {
  description = "Existing Secrets Manager JSON ARN for the worker DB login and Kafka consumer login"
  type        = string
  default     = null
}

variable "stream_secret_arn" {
  description = "Existing Secrets Manager JSON ARN for the stream signing key shared by edge and worker"
  type        = string
  default     = null
}

variable "enable_stream_rotation_key" {
  description = "Read METIS_STREAM_PREVIOUS_SIGNING_SECRET from the shared stream secret during coordinated rotation"
  type        = bool
  default     = false
}

variable "runtime_secret_kms_key_arns" {
  description = "KMS keys needed to read customer-managed encrypted runtime secrets via Secrets Manager"
  type        = list(string)
  default     = []
}

variable "enable_viewer_login" {
  description = "Read DASHBOARD_VIEWER_PASSWORD from the edge secret and enable the read-only login"
  type        = bool
  default     = false
}

variable "kafka_bootstrap_servers" {
  description = "Redpanda Cloud / Confluent Cloud / AWS MSK bootstrap servers"
  type        = string
}

variable "kafka_egress_cidrs" {
  description = "Specific IPv4 ranges for all advertised Kafka brokers (private connectivity recommended)"
  type        = list(string)
  default     = []
  validation {
    condition = alltrue([
      for cidr in var.kafka_egress_cidrs : can(regex("^[0-9.]+/([1-9]|[12][0-9]|3[0-2])$", cidr)) && can(cidrhost(cidr, 0))
    ])
    error_message = "Kafka egress must use specific IPv4 CIDRs."
  }
}

variable "kafka_port" {
  description = "SASL over TLS port used by bootstrap and advertised Kafka broker endpoints"
  type        = number
  default     = 9092
  validation {
    condition     = var.kafka_port >= 1 && var.kafka_port <= 65535 && floor(var.kafka_port) == var.kafka_port
    error_message = "Kafka port must be an integer between 1 and 65535."
  }
}

variable "kafka_sasl_mechanism" {
  description = "Kafka SASL mechanism (SCRAM-SHA-256, SCRAM-SHA-512, or PLAIN)"
  type        = string
  default     = "SCRAM-SHA-256"

  validation {
    condition     = contains(["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"], var.kafka_sasl_mechanism)
    error_message = "kafka_sasl_mechanism must be one of PLAIN, SCRAM-SHA-256, or SCRAM-SHA-512."
  }
}

variable "kafka_usage_topic" {
  description = "Primary Kafka/Redpanda topic for sanitized OTLP usage events"
  type        = string
  default     = "metis.usage.events"
}

variable "kafka_metrics_topic" {
  description = "Kafka/Redpanda topic for high-volume OTLP metric points"
  type        = string
  default     = "metis.metrics.points"
}

variable "kafka_content_topic" {
  description = "Isolated Kafka/Redpanda topic for opt-in prompt/response content captures"
  type        = string
  default     = "metis.content.captures"
}

variable "kafka_dlq_topic" {
  description = "Dead-letter queue topic for failed/poison telemetry records"
  type        = string
  default     = "metis.ingest.dlq"
}

variable "maintenance_secret_arn" {
  description = "Optional Secrets Manager JSON ARN holding MAINTENANCE_DATABASE_URL for scheduled partition maintenance"
  type        = string
  default     = null
}

variable "db_maintenance_schedule" {
  description = "EventBridge schedule expression for the daily database partition maintenance task"
  type        = string
  default     = "cron(15 3 * * ? *)"
}

variable "retention_days" {
  description = "Retention window in days for telemetry partitions"
  type        = number
  default     = 90

  validation {
    condition     = var.retention_days >= 1 && var.retention_days <= 3650 && floor(var.retention_days) == var.retention_days
    error_message = "retention_days must be an integer between 1 and 3650."
  }
}

variable "platform_telemetry_retention_days" {
  description = "Retention window in days for platform HTTP, pipeline, and instance snapshot telemetry"
  type        = number
  default     = 90

  validation {
    condition     = var.platform_telemetry_retention_days >= 1 && var.platform_telemetry_retention_days <= 3650 && floor(var.platform_telemetry_retention_days) == var.platform_telemetry_retention_days
    error_message = "platform_telemetry_retention_days must be an integer between 1 and 3650."
  }
}

variable "security_event_retention_days" {
  description = "Retention window in days for authentication and DLQ metadata"
  type        = number
  default     = 30

  validation {
    condition     = var.security_event_retention_days >= 1 && var.security_event_retention_days <= 3650 && floor(var.security_event_retention_days) == var.security_event_retention_days
    error_message = "security_event_retention_days must be an integer between 1 and 3650."
  }
}

variable "audit_log_retention_days" {
  description = "Retention window in days for workspace Changes audit logs"
  type        = number
  default     = 365

  validation {
    condition     = var.audit_log_retention_days >= 1 && var.audit_log_retention_days <= 3650 && floor(var.audit_log_retention_days) == var.audit_log_retention_days
    error_message = "audit_log_retention_days must be an integer between 1 and 3650."
  }
}

variable "enable_cloudwatch_alarms" {
  description = "Create baseline CloudWatch alarms for ALB 5XX, RDS CPU/memory/connections/storage, ECS edge/worker health, and maintenance failures"
  type        = bool
  default     = true
}

variable "alarm_sns_topic_arn" {
  description = "Optional SNS topic ARN notified when baseline CloudWatch alarms trigger or recover"
  type        = string
  default     = null
}
