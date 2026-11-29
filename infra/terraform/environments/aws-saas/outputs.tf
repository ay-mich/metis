output "alb_dns_name" {
  description = "Public DNS name of the Metis Application Load Balancer"
  value       = aws_lb.metis.dns_name
}

output "rds_endpoint" {
  description = "Private RDS PostgreSQL 16 endpoint"
  value       = aws_db_instance.postgres.address
}

output "ecs_cluster_name" {
  description = "ECS cluster hosting metis-edge and metis-worker services"
  value       = aws_ecs_cluster.metis.name
}
