output "metis_url" {
  description = "Metis Dashboard & OTLP Edge URL"
  value       = "http://localhost:${var.metis_port}"
}

output "redpanda_console_url" {
  description = "Redpanda Console UI URL for inspecting topics, lag, and DLQ"
  value       = "http://localhost:${var.redpanda_console_port}"
}

output "redpanda_bootstrap_external" {
  description = "External Kafka bootstrap address for local CLI tools (rpk)"
  value       = "localhost:${var.redpanda_external_port}"
}
