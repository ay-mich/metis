variable "aws_region" {
  description = "AWS region for Metis SaaS deployment"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Deployment environment label (e.g. prod, staging)"
  type        = string
  default     = "prod"
}

variable "vpc_id" {
  description = "Existing VPC ID for ECS Fargate, ALB, and RDS"
  type        = string
}

variable "public_subnet_ids" {
  description = "Public subnet IDs for the Application Load Balancer"
  type        = list(string)
}

variable "private_subnet_ids" {
  description = "Private subnet IDs for ECS tasks and RDS PostgreSQL"
  type        = list(string)
}

variable "metis_image" {
  description = "Container image URI in ECR or GHCR (e.g. 123456789012.dkr.ecr.us-east-1.amazonaws.com/metis:0.15.0)"
  type        = string
}

variable "public_url" {
  description = "Public HTTPS base URL for Metis SaaS (e.g. https://app.metis.dev)"
  type        = string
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

variable "db_password" {
  description = "RDS master password (pass via TF_VAR_db_password or Secrets Manager)"
  type        = string
  sensitive   = true
}

variable "session_secret" {
  description = "Metis dashboard session signing secret"
  type        = string
  sensitive   = true
}

variable "auth_mode" {
  description = "Metis dashboard authentication mode (password or none)"
  type        = string
  default     = "password"

  validation {
    condition     = contains(["password", "none"], var.auth_mode)
    error_message = "auth_mode must be either \"password\" or \"none\"."
  }
}

variable "admin_password" {
  description = "Metis dashboard admin password when auth_mode is password (pass via TF_VAR_admin_password)"
  type        = string
  sensitive   = true
}

variable "kafka_bootstrap_servers" {
  description = "Redpanda Cloud / Confluent Cloud / AWS MSK bootstrap servers"
  type        = string
}

variable "kafka_security_protocol" {
  description = "Kafka security protocol (SASL_SSL for Redpanda Cloud / Confluent / AWS MSK SASL/SCRAM)"
  type        = string
  default     = "SASL_SSL"

  validation {
    condition     = contains(["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"], var.kafka_security_protocol)
    error_message = "kafka_security_protocol must be one of PLAINTEXT, SSL, SASL_PLAINTEXT, or SASL_SSL."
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

variable "kafka_sasl_username" {
  description = "Redpanda / Kafka SASL username"
  type        = string
  sensitive   = true
}

variable "kafka_sasl_password" {
  description = "Redpanda / Kafka SASL password"
  type        = string
  sensitive   = true
}

variable "kafka_events_topic" {
  description = "Primary Kafka/Redpanda topic for sanitized OTLP events"
  type        = string
  default     = "metis.otlp.events"
}

variable "kafka_dlq_topic" {
  description = "Dead-letter queue topic for failed/poison telemetry records"
  type        = string
  default     = "metis.otlp.dlq"
}

variable "kafka_auto_create_topics" {
  description = "Whether Metis should attempt to auto-create Kafka topics on startup (disable in managed/prod clusters)"
  type        = bool
  default     = false
}

variable "kafka_replication_factor" {
  description = "Replication factor used if topic creation is enabled"
  type        = number
  default     = 3

  validation {
    condition     = var.kafka_replication_factor >= 1
    error_message = "kafka_replication_factor must be at least 1."
  }
}
