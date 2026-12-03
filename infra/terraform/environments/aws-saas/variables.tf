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
  description = "Private ALB subnet IDs, or public ALB subnet IDs when public ingest is enabled"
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

variable "worker_desired_count" {
  description = "Number of Metis Redpanda consumer worker ECS tasks"
  type        = number
  default     = 2

  validation {
    condition     = var.worker_desired_count >= 1
    error_message = "worker_desired_count must be at least 1."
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
