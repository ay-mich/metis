variable "metis_image" {
  description = "Pre-built Metis Docker image (build with: docker build -t metis-app:latest .)"
  type        = string
  default     = "metis-app:latest"
}

variable "bind_address" {
  description = "Host IP address to bind published container ports to (default 127.0.0.1 for local-only access)"
  type        = string
  default     = "127.0.0.1"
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

variable "redpanda_external_port" {
  description = "Host port exposed for external Kafka/Redpanda clients"
  type        = number
  default     = 19092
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

variable "events_topic" {
  description = "Primary Redpanda topic for sanitized OTLP telemetry events"
  type        = string
  default     = "metis.otlp.events"
}

variable "dlq_topic" {
  description = "Dead-letter queue topic for malformed or unflushable records"
  type        = string
  default     = "metis.otlp.dlq"
}

variable "public_url" {
  description = "Public URL advertised in setup snippets and install.sh"
  type        = string
  default     = "http://localhost:8000"
}
