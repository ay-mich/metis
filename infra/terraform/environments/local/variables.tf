variable "metis_image" {
  description = "Pre-built Metis Docker image (build with: docker build -t metis-app:latest .)"
  type        = string
  default     = "metis-app:latest"
}

variable "bind_address" {
  description = "Host IP address to bind published container ports to (default 127.0.0.1 for local-only access)"
  type        = string
  default     = "127.0.0.1"
  validation {
    condition     = var.bind_address == "127.0.0.1"
    error_message = "The unauthenticated local environment must bind to loopback."
  }
}

variable "metis_port" {
  description = "Host port exposed for Metis Dashboard and OTLP HTTP edge"
  type        = number
  default     = 8000
}

variable "redpanda_console_port" {
  description = "Host port exposed for Redpanda Console UI"
  type        = number
  default     = 8080
}

variable "enable_console" {
  description = "Enable the local-only Redpanda Console for diagnostics"
  type        = bool
  default     = false
}

variable "redpanda_image" {
  description = "Redpanda image pinned by digest. Override only during supported stepwise upgrades."
  type        = string
  default     = "docker.redpanda.com/redpandadata/redpanda:v26.3.1@sha256:260532f70fd840bf2159106bd4ef900f199c1f5ca2a23cb362642320513b90f5"
  validation {
    condition     = can(regex("@sha256:[a-f0-9]{64}$", var.redpanda_image))
    error_message = "Redpanda images must be pinned by digest."
  }
}

variable "postgres_user" {
  description = "PostgreSQL username"
  type        = string
  default     = "metis"
}

variable "postgres_password" {
  description = "PostgreSQL password"
  type        = string
  default     = "metis"
  sensitive   = true
}

variable "postgres_db" {
  description = "PostgreSQL database name"
  type        = string
  default     = "metis"
}

variable "worker_replicas" {
  description = "Number of Metis Redpanda consumer worker containers"
  type        = number
  default     = 1

  validation {
    condition     = var.worker_replicas >= 1
    error_message = "worker_replicas must be at least 1."
  }
}

variable "kafka_stream_id" {
  description = "Replay ledger generation. Change it and the consumer group when replacing broker topics."
  type        = string
  default     = "local"
}

variable "kafka_consumer_group" {
  description = "Consumer group for the current broker generation"
  type        = string
  default     = "metis-ingest-workers"
}

variable "kafka_adopt_existing_stream_topics" {
  description = "Allow existing checkpoint ledgers to bind to the verified original broker topics"
  type        = bool
  default     = false
}

variable "usage_topic" {
  description = "Primary Redpanda topic for sanitized OTLP usage events"
  type        = string
  default     = "metis.usage.events"
}

variable "metrics_topic" {
  description = "Redpanda topic for high-volume OTLP metric points"
  type        = string
  default     = "metis.metrics.points"
}

variable "content_topic" {
  description = "Isolated Redpanda topic for opt-in prompt/response content captures"
  type        = string
  default     = "metis.content.captures"
}

variable "dlq_topic" {
  description = "Dead-letter queue topic for malformed or unflushable records"
  type        = string
  default     = "metis.ingest.dlq"
}

variable "public_url" {
  description = "Public URL advertised in setup snippets and install.sh"
  type        = string
  default     = "http://localhost:8000"
}
