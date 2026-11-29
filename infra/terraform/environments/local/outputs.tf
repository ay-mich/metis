output "metis_url" {
  description = "Metis Dashboard & OTLP Edge URL"
  value       = "http://localhost:${var.metis_port}"
}

output "redpanda_console_url" {
  description = "Redpanda Console UI URL for inspecting topics, lag, and DLQ"
  value       = var.enable_console ? "http://localhost:${var.redpanda_console_port}" : null
}
