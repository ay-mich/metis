locals {
  name_prefix  = "metis-${var.environment}"
  database_url = "postgresql://${var.db_username}:${urlencode(var.db_password)}@${aws_db_instance.postgres.address}:5432/metis?sslmode=require"
}

# ── Security Groups ──────────────────────────────────────────────────────────

resource "aws_security_group" "alb" {
  name        = "${local.name_prefix}-alb"
  description = "Public HTTPS ingress for Metis ALB"
  vpc_id      = var.vpc_id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "ecs" {
  name        = "${local.name_prefix}-ecs"
  description = "Metis ECS Fargate Edge tasks"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_vpc_security_group_egress_rule" "alb_to_ecs" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.ecs.id
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
  description                  = "Forward traffic from ALB to Metis Edge ECS tasks on port 8000"
}

resource "aws_security_group" "ecs_worker" {
  name        = "${local.name_prefix}-ecs-worker"
  description = "Metis ECS Fargate Worker tasks (egress only)"
  vpc_id      = var.vpc_id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "rds" {
  name        = "${local.name_prefix}-rds"
  description = "PostgreSQL 16 access restricted to Metis ECS tasks"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.ecs.id, aws_security_group.ecs_worker.id]
  }
}

# ── RDS PostgreSQL 16 ────────────────────────────────────────────────────────

resource "aws_db_subnet_group" "postgres" {
  name       = "${local.name_prefix}-pg-subnets"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_instance" "postgres" {
  identifier                = "${local.name_prefix}-postgres"
  engine                    = "postgres"
  engine_version            = "16.4"
  instance_class            = var.db_instance_class
  allocated_storage         = 100
  max_allocated_storage     = 1000
  storage_encrypted         = true
  multi_az                  = var.environment == "prod"
  publicly_accessible       = false
  db_name                   = "metis"
  username                  = var.db_username
  password                  = var.db_password
  db_subnet_group_name      = aws_db_subnet_group.postgres.name
  vpc_security_group_ids    = [aws_security_group.rds.id]
  backup_retention_period   = 14
  deletion_protection       = var.environment == "prod"
  skip_final_snapshot       = var.environment != "prod"
  final_snapshot_identifier = var.environment == "prod" ? "${local.name_prefix}-postgres-final" : null
}

# ── Secrets Manager ──────────────────────────────────────────────────────────

resource "aws_secretsmanager_secret" "runtime" {
  name = "${local.name_prefix}/runtime"
}

resource "aws_secretsmanager_secret_version" "runtime" {
  secret_id = aws_secretsmanager_secret.runtime.id
  secret_string = jsonencode({
    DATABASE_URL        = local.database_url
    SESSION_SECRET      = var.session_secret
    ADMIN_PASSWORD      = var.admin_password
    KAFKA_SASL_USERNAME = var.kafka_sasl_username
    KAFKA_SASL_PASSWORD = var.kafka_sasl_password
  })
}

# ── IAM & CloudWatch Logs ────────────────────────────────────────────────────

resource "aws_cloudwatch_log_group" "metis" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 30
}

resource "aws_iam_role" "ecs_execution" {
  name = "${local.name_prefix}-ecs-exec"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ecs_execution_managed" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "ecs_secrets" {
  name = "${local.name_prefix}-secrets"
  role = aws_iam_role.ecs_execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = [aws_secretsmanager_secret.runtime.arn]
    }]
  })
}

# ── Application Load Balancer ────────────────────────────────────────────────

resource "aws_lb" "metis" {
  name                       = "${local.name_prefix}-alb"
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = var.public_subnet_ids
  drop_invalid_header_fields = true
  enable_deletion_protection = var.environment == "prod"
}

resource "aws_lb_target_group" "edge" {
  name        = "${local.name_prefix}-edge"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = var.vpc_id

  # /healthz stays 200 (degraded) during a PostgreSQL-only outage so warm-key OTLP
  # ingestion continues flowing to Redpanda; monitor /readyz/ingest and /readyz/dashboard separately.
  health_check {
    path                = "/healthz"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.metis.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.acm_certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.edge.arn
  }
}

# ── ECS Cluster, Stateless Edge Service & Redpanda Consumer Worker Service ───

resource "aws_ecs_cluster" "metis" {
  name = local.name_prefix

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

locals {
  common_env = [
    { name = "INGEST_BACKEND", value = "redpanda" },
    { name = "KAFKA_BOOTSTRAP_SERVERS", value = var.kafka_bootstrap_servers },
    { name = "KAFKA_SECURITY_PROTOCOL", value = var.kafka_security_protocol },
    { name = "KAFKA_SASL_MECHANISM", value = var.kafka_sasl_mechanism },
    { name = "KAFKA_EVENTS_TOPIC", value = var.kafka_events_topic },
    { name = "KAFKA_DLQ_TOPIC", value = var.kafka_dlq_topic },
    { name = "KAFKA_CONSUMER_GROUP", value = "${local.name_prefix}-workers" },
    { name = "KAFKA_STREAM_ID", value = local.name_prefix },
    { name = "KAFKA_AUTO_CREATE_TOPICS", value = tostring(var.kafka_auto_create_topics) },
    { name = "KAFKA_REPLICATION_FACTOR", value = tostring(var.kafka_replication_factor) },
  ]

  common_secrets = [
    { name = "DATABASE_URL", valueFrom = "${aws_secretsmanager_secret.runtime.arn}:DATABASE_URL::" },
    { name = "KAFKA_SASL_USERNAME", valueFrom = "${aws_secretsmanager_secret.runtime.arn}:KAFKA_SASL_USERNAME::" },
    { name = "KAFKA_SASL_PASSWORD", valueFrom = "${aws_secretsmanager_secret.runtime.arn}:KAFKA_SASL_PASSWORD::" },
  ]

  edge_env = concat(local.common_env, [
    { name = "METIS_RUN_MODE", value = "edge" },
    { name = "PUBLIC_URL", value = var.public_url },
    { name = "AUTH_MODE", value = var.auth_mode },
  ])

  edge_secrets = concat(local.common_secrets, [
    { name = "SESSION_SECRET", valueFrom = "${aws_secretsmanager_secret.runtime.arn}:SESSION_SECRET::" },
    { name = "ADMIN_PASSWORD", valueFrom = "${aws_secretsmanager_secret.runtime.arn}:ADMIN_PASSWORD::" },
  ])
}

resource "aws_ecs_task_definition" "edge" {
  family                   = "${local.name_prefix}-edge"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs_execution.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([{
    name         = "metis-edge"
    image        = var.metis_image
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    environment  = local.edge_env
    secrets      = local.edge_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.metis.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "edge"
      }
    }
  }])
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${local.name_prefix}-worker"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs_execution.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  container_definitions = jsonencode([{
    name      = "metis-worker"
    image     = var.metis_image
    essential = true
    command   = ["python", "-m", "metis.worker_main"]
    environment = concat(local.common_env, [
      { name = "METIS_RUN_MODE", value = "worker" },
      { name = "WORKER_HEALTH_PORT", value = "8001" },
    ])
    secrets = local.common_secrets
    healthCheck = {
      command     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=2)\""]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 20
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.metis.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "worker"
      }
    }
  }])
}

resource "aws_ecs_service" "edge" {
  name                              = "${local.name_prefix}-edge"
  cluster                           = aws_ecs_cluster.metis.id
  task_definition                   = aws_ecs_task_definition.edge.arn
  desired_count                     = var.edge_desired_count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.ecs.id]
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.edge.arn
    container_name   = "metis-edge"
    container_port   = 8000
  }

  depends_on = [
    aws_lb_listener.https,
    aws_secretsmanager_secret_version.runtime,
    aws_iam_role_policy.ecs_secrets,
    aws_iam_role_policy_attachment.ecs_execution_managed,
    aws_db_instance.postgres,
  ]
}

resource "aws_ecs_service" "worker" {
  name            = "${local.name_prefix}-worker"
  cluster         = aws_ecs_cluster.metis.id
  task_definition = aws_ecs_task_definition.worker.arn
  desired_count   = var.worker_desired_count
  launch_type     = "FARGATE"

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.ecs_worker.id]
  }

  depends_on = [
    aws_secretsmanager_secret_version.runtime,
    aws_iam_role_policy.ecs_secrets,
    aws_iam_role_policy_attachment.ecs_execution_managed,
    aws_db_instance.postgres,
  ]
}
