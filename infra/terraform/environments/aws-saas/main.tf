locals {
  name_prefix = "metis-${var.environment}"
  trusted_proxy_cidrs = [
    for subnet in data.aws_subnet.alb : subnet.cidr_block
  ]
  execution_secrets = {
    edge   = var.edge_secret_arn
    worker = var.worker_secret_arn
  }
  application_secret_arns = var.enable_application ? local.execution_secrets : {}
  oidc_enabled            = contains(["oidc", "hybrid"], var.dashboard_auth_mode)
  password_enabled        = contains(["password", "hybrid"], var.dashboard_auth_mode)
  dashboard_sources       = var.enable_public_dashboard ? ["0.0.0.0/0"] : var.dashboard_cidrs
  ingest_sources          = distinct(concat(var.dashboard_cidrs, var.ingest_cidrs))
  webhook_sources         = var.billing_enabled ? distinct(var.stripe_webhook_cidrs) : []
  enable_maintenance      = var.enable_application && var.maintenance_secret_arn != null
  alarm_actions           = var.alarm_sns_topic_arn == null ? [] : [var.alarm_sns_topic_arn]
}

data "aws_subnet" "alb" {
  for_each = toset(var.alb_subnet_ids)
  id       = each.value
}

resource "aws_security_group" "alb" {
  name        = "${local.name_prefix}-alb-restricted"
  description = "Authorized HTTPS ingress for Metis"
  vpc_id      = var.vpc_id

  lifecycle { create_before_destroy = true }
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  for_each          = toset(concat(local.dashboard_sources, local.ingest_sources, local.webhook_sources))
  security_group_id = aws_security_group.alb.id
  description       = "Dashboard networks and allowed telemetry sources"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  cidr_ipv4         = each.value
}

resource "aws_security_group" "ecs" {
  name        = "${local.name_prefix}-ecs-restricted"
  description = "Metis ECS Fargate Edge tasks"
  vpc_id      = var.vpc_id

  lifecycle { create_before_destroy = true }
}

resource "aws_vpc_security_group_ingress_rule" "ecs_from_alb" {
  security_group_id            = aws_security_group.ecs.id
  referenced_security_group_id = aws_security_group.alb.id
  description                  = "Metis requests from the application load balancer"
  from_port                    = 8000
  to_port                      = 8000
  ip_protocol                  = "tcp"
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
  name        = "${local.name_prefix}-ecs-worker-restricted"
  description = "Metis ECS Fargate Worker tasks (egress only)"
  vpc_id      = var.vpc_id

  lifecycle { create_before_destroy = true }
}

resource "aws_security_group" "ecs_maintenance" {
  count       = local.enable_maintenance ? 1 : 0
  name        = "${local.name_prefix}-ecs-maintenance-restricted"
  description = "Metis ECS Fargate scheduled maintenance task (egress only)"
  vpc_id      = var.vpc_id

  lifecycle { create_before_destroy = true }
}

resource "aws_security_group" "rds" {
  name        = "${local.name_prefix}-rds-restricted"
  description = "PostgreSQL access for the runtime and maintenance roles"
  vpc_id      = var.vpc_id

  lifecycle { create_before_destroy = true }
}

resource "aws_vpc_security_group_ingress_rule" "rds" {
  for_each = merge(
    local.task_security_groups,
    var.database_admin_security_group_id == null ? {} : { admin = var.database_admin_security_group_id },
    local.enable_maintenance ? { maintenance = aws_security_group.ecs_maintenance[0].id } : {},
  )
  security_group_id            = aws_security_group.rds.id
  referenced_security_group_id = each.value
  description                  = "PostgreSQL from Metis tasks and private migration runner"
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}

locals {
  task_security_groups = {
    edge   = aws_security_group.ecs.id
    worker = aws_security_group.ecs_worker.id
  }
  task_egress = {
    for pair in setproduct(keys(local.task_security_groups), toset(var.service_https_egress_cidrs)) :
    "${pair[0]}:${pair[1]}" => { service = pair[0], cidr = pair[1] }
  }
  kafka_egress = {
    for pair in setproduct(keys(local.task_security_groups), toset(var.kafka_egress_cidrs)) :
    "${pair[0]}:${pair[1]}" => { service = pair[0], cidr = pair[1] }
  }
  service_https_prefixes = {
    for pair in setproduct(keys(local.task_security_groups), toset(var.service_https_prefix_list_ids)) :
    "${pair[0]}:${pair[1]}" => { service = pair[0], prefix_list_id = pair[1] }
  }
}

resource "aws_vpc_security_group_egress_rule" "task_to_rds" {
  for_each                     = local.task_security_groups
  security_group_id            = each.value
  referenced_security_group_id = aws_security_group.rds.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "PostgreSQL to the private Metis database"
}

resource "aws_vpc_security_group_egress_rule" "task_to_aws_endpoints" {
  for_each          = local.task_egress
  security_group_id = local.task_security_groups[each.value.service]
  cidr_ipv4         = each.value.cidr
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS to authorized service endpoints"
}

resource "aws_vpc_security_group_egress_rule" "task_to_aws_prefix_lists" {
  for_each          = local.service_https_prefixes
  security_group_id = local.task_security_groups[each.value.service]
  prefix_list_id    = each.value.prefix_list_id
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS to authorized AWS managed prefix lists"
}

resource "aws_vpc_security_group_egress_rule" "task_to_kafka" {
  for_each          = local.kafka_egress
  security_group_id = local.task_security_groups[each.value.service]
  cidr_ipv4         = each.value.cidr
  from_port         = var.kafka_port
  to_port           = var.kafka_port
  ip_protocol       = "tcp"
  description       = "SASL over TLS to the configured Kafka broker"
}

resource "aws_vpc_security_group_egress_rule" "maintenance_to_rds" {
  count                        = local.enable_maintenance ? 1 : 0
  security_group_id            = aws_security_group.ecs_maintenance[0].id
  referenced_security_group_id = aws_security_group.rds.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "PostgreSQL from scheduled maintenance task to private Metis database"
}

resource "aws_vpc_security_group_egress_rule" "maintenance_to_aws_endpoints" {
  for_each          = local.enable_maintenance ? toset(var.service_https_egress_cidrs) : toset([])
  security_group_id = aws_security_group.ecs_maintenance[0].id
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS from scheduled maintenance task to authorized service endpoints"
}

resource "aws_vpc_security_group_egress_rule" "maintenance_to_aws_prefix_lists" {
  for_each          = local.enable_maintenance ? toset(var.service_https_prefix_list_ids) : toset([])
  security_group_id = aws_security_group.ecs_maintenance[0].id
  prefix_list_id    = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS from scheduled maintenance task to authorized AWS managed prefix lists"
}

resource "aws_db_subnet_group" "postgres" {
  name       = "${local.name_prefix}-pg-subnets"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_parameter_group" "postgres" {
  name   = "${local.name_prefix}-postgres16"
  family = "postgres16"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }

  parameter {
    name  = "random_page_cost"
    value = "1.1"
  }

  parameter {
    name  = "effective_io_concurrency"
    value = "200"
  }

  parameter {
    name  = "work_mem"
    value = "16384"
  }

  parameter {
    name  = "checkpoint_completion_target"
    value = "0.9"
  }

  parameter {
    name  = "autovacuum_vacuum_scale_factor"
    value = "0.05"
  }

  parameter {
    name  = "autovacuum_analyze_scale_factor"
    value = "0.02"
  }

  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }

  parameter {
    name  = "idle_in_transaction_session_timeout"
    value = "60000"
  }
}

resource "aws_db_instance" "postgres" {
  identifier                            = "${local.name_prefix}-postgres"
  engine                                = "postgres"
  engine_version                        = "16"
  auto_minor_version_upgrade            = true
  instance_class                        = var.db_instance_class
  storage_type                          = "gp3"
  allocated_storage                     = 100
  max_allocated_storage                 = 1000
  storage_encrypted                     = true
  performance_insights_enabled          = true
  performance_insights_retention_period = 7
  multi_az                              = var.environment == "prod"
  publicly_accessible                   = false
  db_name                               = "metis"
  username                              = var.db_username
  manage_master_user_password           = true
  parameter_group_name                  = aws_db_parameter_group.postgres.name
  db_subnet_group_name                  = aws_db_subnet_group.postgres.name
  vpc_security_group_ids                = [aws_security_group.rds.id]
  backup_retention_period               = 14
  copy_tags_to_snapshot                 = true
  enabled_cloudwatch_logs_exports       = ["postgresql"]
  deletion_protection                   = var.environment == "prod"
  skip_final_snapshot                   = var.environment != "prod"
  final_snapshot_identifier             = var.environment == "prod" ? "${local.name_prefix}-postgres-final" : null
}

resource "aws_cloudwatch_log_group" "metis" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 30
  kms_key_id        = var.logs_kms_key_arn
}

resource "aws_iam_role" "ecs_execution" {
  for_each = local.application_secret_arns
  name     = "${local.name_prefix}-${each.key}-exec"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })

  lifecycle {
    precondition {
      condition = (
        var.edge_secret_arn != null && var.worker_secret_arn != null && var.stream_secret_arn != null &&
        length(distinct([var.edge_secret_arn, var.worker_secret_arn, var.stream_secret_arn])) == 3 &&
        length(var.kafka_egress_cidrs) > 0 &&
        length(var.service_https_egress_cidrs) + length(var.service_https_prefix_list_ids) > 0
      )
      error_message = "Starting Metis requires three distinct secret ARNs and explicit Kafka and HTTPS egress destinations."
    }
  }
}

data "aws_caller_identity" "current" {}

resource "aws_iam_role_policy_attachment" "ecs_execution_managed" {
  for_each   = aws_iam_role.ecs_execution
  role       = each.value.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "ecs_secrets" {
  for_each = local.application_secret_arns
  name     = "${local.name_prefix}-${each.key}-secrets"
  role     = aws_iam_role.ecs_execution[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = [each.value, var.stream_secret_arn]
      }], length(var.runtime_secret_kms_key_arns) == 0 ? [] : [{
      Effect   = "Allow"
      Action   = ["kms:Decrypt"]
      Resource = var.runtime_secret_kms_key_arns
      Condition = {
        StringEquals = { "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com" }
      }
    }])
  })
}

resource "aws_lb" "metis" {
  name                       = "${local.name_prefix}-alb"
  internal                   = !(var.enable_public_ingest || var.enable_public_dashboard || var.billing_enabled)
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = var.alb_subnet_ids
  drop_invalid_header_fields = true
  desync_mitigation_mode     = "strictest"
  preserve_host_header       = true
  enable_deletion_protection = var.environment == "prod"

  dynamic "access_logs" {
    for_each = var.alb_access_logs_bucket == null ? [] : [var.alb_access_logs_bucket]
    content {
      enabled = true
      bucket  = access_logs.value
      prefix  = local.name_prefix
    }
  }

  lifecycle {
    precondition {
      condition     = !var.enable_public_dashboard || var.dashboard_auth_mode == "oidc"
      error_message = "Public dashboard access requires named OIDC authentication."
    }
    precondition {
      condition     = !var.billing_enabled || (local.oidc_enabled && length(local.webhook_sources) > 0)
      error_message = "Hosted billing requires OIDC and Stripe webhook delivery CIDRs."
    }
    precondition {
      condition     = !var.public_signup_enabled || local.oidc_enabled
      error_message = "Public signup requires OIDC."
    }
    precondition {
      condition     = !local.oidc_enabled || var.alb_access_logs_bucket == null
      error_message = "ALB access logs include OIDC callback and invitation query credentials. Disable these logs for OIDC."
    }
  }
}

resource "aws_wafv2_web_acl_association" "alb" {
  count        = var.alb_web_acl_arn == null ? 0 : 1
  resource_arn = aws_lb.metis.arn
  web_acl_arn  = var.alb_web_acl_arn
}

resource "aws_lb_target_group" "edge" {
  name        = "${local.name_prefix}-edge"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = var.vpc_id

  health_check {
    path                = "/livez"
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
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
}

moved {
  from = aws_lb_listener_rule.ingest
  to   = aws_lb_listener_rule.ingest["0"]
}

resource "aws_lb_listener_rule" "ingest" {
  # Three paths and POST leave room for one CIDR within the five-value rule limit.
  for_each     = { for i, group in chunklist(local.ingest_sources, 1) : tostring(i) => group }
  listener_arn = aws_lb_listener.https.arn
  priority     = 10 + tonumber(each.key)

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.edge.arn
  }

  condition {
    path_pattern { values = ["/v1/logs", "/v1/metrics", "/v1/traces"] }
  }

  condition {
    http_request_method { values = ["POST"] }
  }

  condition {
    source_ip { values = each.value }
  }
}

resource "aws_lb_listener_rule" "agent_config" {
  for_each     = { for i, group in chunklist(local.ingest_sources, 3) : tostring(i) => group }
  listener_arn = aws_lb_listener.https.arn
  priority     = 500 + tonumber(each.key)

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.edge.arn
  }

  condition {
    path_pattern { values = ["/v1/agent-config"] }
  }

  condition {
    http_request_method { values = ["GET"] }
  }

  condition {
    source_ip { values = each.value }
  }
}

resource "aws_lb_listener_rule" "stripe_webhook" {
  for_each     = { for i, group in chunklist(local.webhook_sources, 3) : tostring(i) => group }
  listener_arn = aws_lb_listener.https.arn
  priority     = 1000 + tonumber(each.key)
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.edge.arn
  }
  condition {
    path_pattern { values = ["/api/v1/billing/webhook"] }
  }
  condition {
    http_request_method { values = ["POST"] }
  }
  condition {
    source_ip { values = each.value }
  }
}

resource "aws_lb_listener_rule" "reject_unapproved_ingest" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 2000
  action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
  condition {
    path_pattern { values = ["/v1/*", "/api/v1/billing/webhook"] }
  }
}

resource "aws_lb_listener_rule" "dashboard" {
  # ALB supports up to three matches per source-IP condition.
  for_each     = { for i, group in chunklist(local.dashboard_sources, 3) : tostring(i) => group }
  listener_arn = aws_lb_listener.https.arn
  priority     = 3000 + tonumber(each.key)

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.edge.arn
  }

  condition {
    source_ip { values = each.value }
  }
}

resource "aws_ecs_cluster" "metis" {
  name = local.name_prefix

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

locals {
  kafka_stream_id      = coalesce(var.kafka_stream_id, local.name_prefix)
  kafka_consumer_group = local.kafka_stream_id == local.name_prefix ? "${local.name_prefix}-workers" : "${local.name_prefix}-workers-${local.kafka_stream_id}"
  common_env = [
    { name = "DEPLOYMENT_MODE", value = "shared" },
    { name = "METIS_MANAGE_SCHEMA", value = "false" },
    { name = "INGEST_BACKEND", value = "redpanda" },
    { name = "KAFKA_BOOTSTRAP_SERVERS", value = var.kafka_bootstrap_servers },
    { name = "KAFKA_SECURITY_PROTOCOL", value = "SASL_SSL" },
    { name = "KAFKA_SASL_MECHANISM", value = var.kafka_sasl_mechanism },
    { name = "KAFKA_USAGE_TOPIC", value = var.kafka_usage_topic },
    { name = "KAFKA_METRICS_TOPIC", value = var.kafka_metrics_topic },
    { name = "KAFKA_CONTENT_TOPIC", value = var.kafka_content_topic },
    { name = "KAFKA_DLQ_TOPIC", value = var.kafka_dlq_topic },
    { name = "KAFKA_CONSUMER_GROUP", value = local.kafka_consumer_group },
    { name = "KAFKA_STREAM_ID", value = local.kafka_stream_id },
    { name = "KAFKA_AUTO_CREATE_TOPICS", value = "false" },
    { name = "BILLING_ENABLED", value = tostring(var.billing_enabled) },
    { name = "RETENTION_DAYS", value = tostring(var.retention_days) },
    { name = "LOG_FORMAT", value = var.log_format },
    { name = "METRICS_ENABLED", value = tostring(var.metrics_enabled) },
    { name = "CLOUDWATCH_PIPELINE_SCOPE", value = var.enable_cloudwatch_alarms ? local.name_prefix : "" },
  ]

  edge_env = concat(local.common_env, [
    { name = "METIS_RUN_MODE", value = "edge" },
    { name = "PUBLIC_URL", value = var.public_url },
    { name = "AUTH_MODE", value = var.dashboard_auth_mode },
    { name = "OIDC_ISSUER_URL", value = var.oidc_issuer_url },
    { name = "OIDC_PROVIDER_NAME", value = var.oidc_provider_name },
    { name = "OIDC_ALLOWED_DOMAINS", value = var.oidc_allowed_domains },
    { name = "OIDC_BOOTSTRAP_OWNER_EMAIL", value = var.oidc_bootstrap_owner_email },
    { name = "OPERATOR_EMAILS", value = var.operator_emails },
    { name = "PUBLIC_SIGNUP_ENABLED", value = tostring(var.public_signup_enabled) },
    { name = "MAX_WORKSPACES_PER_USER", value = tostring(var.max_workspaces_per_user) },
    { name = "MAX_PENDING_INVITATIONS_PER_WORKSPACE", value = tostring(var.max_pending_invitations_per_workspace) },
    { name = "INGEST_KEY_CACHE_TTL_SECONDS", value = tostring(var.ingest_key_cache_ttl_seconds) },
    { name = "TRUSTED_PROXY_CIDRS", value = join(",", local.trusted_proxy_cidrs) },
  ])

  common_secret_names = ["DATABASE_URL", "KAFKA_SASL_USERNAME", "KAFKA_SASL_PASSWORD"]
  edge_secret_names = concat(
    local.common_secret_names,
    ["SESSION_SECRET"],
    local.password_enabled ? ["ADMIN_PASSWORD"] : [],
    local.password_enabled && var.enable_viewer_login ? ["DASHBOARD_VIEWER_PASSWORD"] : [],
    local.oidc_enabled ? ["OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET"] : [],
    var.billing_enabled ? ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_ID_PRO", "STRIPE_PRICE_ID_TEAM"] : [],
  )
  stream_secret_names = concat(
    ["METIS_STREAM_SIGNING_SECRET"],
    var.enable_stream_rotation_key ? ["METIS_STREAM_PREVIOUS_SIGNING_SECRET"] : [],
  )
  stream_secrets = var.enable_application ? [
    for name in local.stream_secret_names : { name = name, valueFrom = "${var.stream_secret_arn}:${name}::" }
  ] : []
  edge_secrets = var.enable_application ? concat([
    for name in local.edge_secret_names : { name = name, valueFrom = "${var.edge_secret_arn}:${name}::" }
  ], local.stream_secrets) : []
  worker_secrets = var.enable_application ? concat([
    for name in local.common_secret_names : { name = name, valueFrom = "${var.worker_secret_arn}:${name}::" }
  ], local.stream_secrets) : []
  runtime = {
    image                  = var.metis_image
    essential              = true
    user                   = "10001:10001"
    readonlyRootFilesystem = true
    mountPoints            = [{ sourceVolume = "scratch", containerPath = "/tmp", readOnly = false }]
    linuxParameters = {
      capabilities       = { drop = ["ALL"] }
      initProcessEnabled = true
    }
  }
}

resource "aws_ecs_task_definition" "edge" {
  count                    = var.enable_application ? 1 : 0
  family                   = "${local.name_prefix}-edge"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.edge_cpu
  memory                   = var.edge_memory
  execution_role_arn       = aws_iam_role.ecs_execution["edge"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  volume { name = "scratch" }

  container_definitions = jsonencode([merge(local.runtime, {
    name         = "metis-edge"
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
  })])

  lifecycle {
    precondition {
      condition     = var.metis_image != null
      error_message = "Set a scanned and attested Metis image by digest before enabling the application."
    }
  }
}

resource "aws_ecs_task_definition" "worker" {
  count                    = var.enable_application ? 1 : 0
  family                   = "${local.name_prefix}-worker"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.worker_cpu
  memory                   = var.worker_memory
  execution_role_arn       = aws_iam_role.ecs_execution["worker"].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  volume { name = "scratch" }

  container_definitions = jsonencode([merge(local.runtime, {
    name    = "metis-worker"
    image   = var.metis_worker_image == null ? var.metis_image : var.metis_worker_image
    command = ["python", "-m", "metis.worker_main"]
    environment = concat(local.common_env, [
      { name = "METIS_RUN_MODE", value = "worker" },
      { name = "WORKER_HEALTH_PORT", value = "8001" },
      { name = "KAFKA_ADOPT_EXISTING_STREAM_TOPICS", value = tostring(var.kafka_adopt_existing_stream_topics) },
    ])
    secrets = local.worker_secrets
    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/livez', timeout=2)"]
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
  })])

  lifecycle {
    precondition {
      condition     = var.metis_image != null
      error_message = "Set a scanned and attested Metis image by digest before enabling the application."
    }
  }
}

resource "aws_ecs_service" "edge" {
  count                             = var.enable_application ? 1 : 0
  name                              = "${local.name_prefix}-edge"
  cluster                           = aws_ecs_cluster.metis.id
  task_definition                   = aws_ecs_task_definition.edge[0].arn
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

  lifecycle {
    ignore_changes = [desired_count]
  }

  depends_on = [
    aws_ecs_service.worker,
    aws_lb_listener_rule.dashboard,
    aws_lb_listener_rule.ingest,
    aws_lb_listener_rule.agent_config,
    aws_lb_listener_rule.stripe_webhook,
    aws_lb_listener_rule.reject_unapproved_ingest,
    aws_iam_role_policy.ecs_secrets,
    aws_iam_role_policy_attachment.ecs_execution_managed,
    aws_db_instance.postgres,
    aws_vpc_security_group_egress_rule.task_to_aws_endpoints,
    aws_vpc_security_group_egress_rule.task_to_aws_prefix_lists,
    aws_vpc_security_group_egress_rule.task_to_kafka,
    aws_vpc_security_group_egress_rule.task_to_rds,
    aws_vpc_security_group_ingress_rule.rds,
  ]
}

resource "aws_ecs_service" "worker" {
  count                 = var.enable_application ? 1 : 0
  name                  = "${local.name_prefix}-worker"
  cluster               = aws_ecs_cluster.metis.id
  task_definition       = aws_ecs_task_definition.worker[0].arn
  desired_count         = var.worker_desired_count
  launch_type           = "FARGATE"
  wait_for_steady_state = true

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.ecs_worker.id]
  }

  lifecycle {
    ignore_changes = [desired_count]
  }

  depends_on = [
    aws_iam_role_policy.ecs_secrets,
    aws_iam_role_policy_attachment.ecs_execution_managed,
    aws_db_instance.postgres,
    aws_vpc_security_group_egress_rule.task_to_aws_endpoints,
    aws_vpc_security_group_egress_rule.task_to_aws_prefix_lists,
    aws_vpc_security_group_egress_rule.task_to_kafka,
    aws_vpc_security_group_egress_rule.task_to_rds,
    aws_vpc_security_group_ingress_rule.rds,
  ]
}

moved {
  from = aws_ecs_task_definition.edge
  to   = aws_ecs_task_definition.edge[0]
}

moved {
  from = aws_ecs_task_definition.worker
  to   = aws_ecs_task_definition.worker[0]
}

moved {
  from = aws_ecs_service.edge
  to   = aws_ecs_service.edge[0]
}

moved {
  from = aws_ecs_service.worker
  to   = aws_ecs_service.worker[0]
}

resource "aws_appautoscaling_target" "edge" {
  count              = var.enable_application ? 1 : 0
  max_capacity       = var.edge_max_count
  min_capacity       = var.edge_desired_count
  resource_id        = "service/${aws_ecs_cluster.metis.name}/${aws_ecs_service.edge[0].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "edge_cpu" {
  count              = var.enable_application ? 1 : 0
  name               = "${local.name_prefix}-edge-cpu"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.edge[0].resource_id
  scalable_dimension = aws_appautoscaling_target.edge[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.edge[0].service_namespace

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
    target_value       = 70
    scale_in_cooldown  = 300
    scale_out_cooldown = 60
  }
}

resource "aws_appautoscaling_target" "worker" {
  count              = var.enable_application ? 1 : 0
  max_capacity       = var.worker_max_count
  min_capacity       = var.worker_desired_count
  resource_id        = "service/${aws_ecs_cluster.metis.name}/${aws_ecs_service.worker[0].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "worker_cpu" {
  count              = var.enable_application ? 1 : 0
  name               = "${local.name_prefix}-worker-cpu"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.worker[0].resource_id
  scalable_dimension = aws_appautoscaling_target.worker[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.worker[0].service_namespace

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
    target_value       = 70
    scale_in_cooldown  = 300
    scale_out_cooldown = 60
  }
}

resource "aws_iam_role" "ecs_maintenance_execution" {
  count = local.enable_maintenance ? 1 : 0
  name  = "${local.name_prefix}-maintenance-exec"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })

  lifecycle {
    precondition {
      condition     = length(var.service_https_egress_cidrs) + length(var.service_https_prefix_list_ids) > 0
      error_message = "Scheduled database maintenance requires explicit HTTPS egress destinations for ECR and Secrets Manager."
    }
  }
}

resource "aws_iam_role_policy_attachment" "ecs_maintenance_execution_managed" {
  count      = local.enable_maintenance ? 1 : 0
  role       = aws_iam_role.ecs_maintenance_execution[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "ecs_maintenance_secrets" {
  count = local.enable_maintenance ? 1 : 0
  name  = "${local.name_prefix}-maintenance-secrets"
  role  = aws_iam_role.ecs_maintenance_execution[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = [var.maintenance_secret_arn]
      }], length(var.runtime_secret_kms_key_arns) == 0 ? [] : [{
      Effect   = "Allow"
      Action   = ["kms:Decrypt"]
      Resource = var.runtime_secret_kms_key_arns
      Condition = {
        StringEquals = { "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com" }
      }
    }])
  })
}

resource "aws_ecs_task_definition" "maintenance" {
  count                    = local.enable_maintenance ? 1 : 0
  family                   = "${local.name_prefix}-maintenance"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_maintenance_execution[0].arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }

  volume { name = "scratch" }

  container_definitions = jsonencode([merge(local.runtime, {
    name    = "metis-maintenance"
    command = ["python", "-m", "metis.db_admin", "maintain"]
    environment = [
      { name = "METIS_MANAGE_SCHEMA", value = "false" },
      { name = "RETENTION_DAYS", value = tostring(var.retention_days) },
      { name = "PLATFORM_TELEMETRY_RETENTION_DAYS", value = tostring(var.platform_telemetry_retention_days) },
      { name = "SECURITY_EVENT_RETENTION_DAYS", value = tostring(var.security_event_retention_days) },
      { name = "AUDIT_LOG_RETENTION_DAYS", value = tostring(var.audit_log_retention_days) },
    ]
    secrets = [{
      name      = "MAINTENANCE_DATABASE_URL"
      valueFrom = "${var.maintenance_secret_arn}:MAINTENANCE_DATABASE_URL::"
    }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.metis.name
        "awslogs-region"        = var.aws_region
        "awslogs-stream-prefix" = "maintenance"
      }
    }
  })])

  lifecycle {
    precondition {
      condition     = var.metis_image != null
      error_message = "Set a scanned and attested Metis image by digest before enabling scheduled maintenance."
    }
  }
}

resource "aws_cloudwatch_event_rule" "db_maintenance" {
  count               = local.enable_maintenance ? 1 : 0
  name                = "${local.name_prefix}-db-maintenance"
  description         = "Daily Metis PostgreSQL partition and retention maintenance"
  schedule_expression = var.db_maintenance_schedule
}

resource "aws_iam_role" "events_maintenance" {
  count = local.enable_maintenance ? 1 : 0
  name  = "${local.name_prefix}-events-maintenance"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        ArnEquals    = { "aws:SourceArn" = aws_cloudwatch_event_rule.db_maintenance[0].arn }
      }
    }]
  })
}

resource "aws_iam_role_policy" "events_maintenance" {
  count = local.enable_maintenance ? 1 : 0
  name  = "${local.name_prefix}-events-maintenance"
  role  = aws_iam_role.events_maintenance[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecs:RunTask"]
        Resource = [aws_ecs_task_definition.maintenance[0].arn]
        Condition = {
          ArnEquals = { "ecs:cluster" = aws_ecs_cluster.metis.arn }
        }
      },
      {
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = [aws_iam_role.ecs_maintenance_execution[0].arn]
        Condition = {
          StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" }
        }
      }
    ]
  })
}

resource "aws_cloudwatch_event_target" "db_maintenance" {
  count     = local.enable_maintenance ? 1 : 0
  rule      = aws_cloudwatch_event_rule.db_maintenance[0].name
  target_id = "metis-db-maintenance"
  arn       = aws_ecs_cluster.metis.arn
  role_arn  = aws_iam_role.events_maintenance[0].arn

  ecs_target {
    task_definition_arn = aws_ecs_task_definition.maintenance[0].arn
    task_count          = 1
    launch_type         = "FARGATE"

    network_configuration {
      subnets          = var.private_subnet_ids
      security_groups  = [aws_security_group.ecs_maintenance[0].id]
      assign_public_ip = false
    }
  }

  depends_on = [
    aws_iam_role_policy.ecs_maintenance_secrets,
    aws_iam_role_policy_attachment.ecs_maintenance_execution_managed,
    aws_iam_role_policy.events_maintenance,
    aws_db_instance.postgres,
    aws_vpc_security_group_egress_rule.maintenance_to_rds,
    aws_vpc_security_group_egress_rule.maintenance_to_aws_endpoints,
    aws_vpc_security_group_egress_rule.maintenance_to_aws_prefix_lists,
    aws_vpc_security_group_ingress_rule.rds,
  ]
}

resource "aws_cloudwatch_metric_alarm" "alb_5xx" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-alb-5xx"
  alarm_description   = "Metis ALB or Edge target 5XX responses exceeded threshold"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  metric_query {
    id          = "total_5xx"
    expression  = "target_5xx + elb_5xx"
    label       = "Total 5XX Errors"
    return_data = true
  }

  metric_query {
    id = "target_5xx"
    metric {
      metric_name = "HTTPCode_Target_5XX_Count"
      namespace   = "AWS/ApplicationELB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = aws_lb.metis.arn_suffix
      }
    }
  }

  metric_query {
    id = "elb_5xx"
    metric {
      metric_name = "HTTPCode_ELB_5XX_Count"
      namespace   = "AWS/ApplicationELB"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = aws_lb.metis.arn_suffix
      }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu_high" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-rds-cpu-high"
  alarm_description   = "Metis RDS PostgreSQL CPU utilization exceeded 80%"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "CPUUtilization"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgres.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_free_storage_low" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-rds-free-storage-low"
  alarm_description   = "Metis RDS PostgreSQL free storage dropped below 10 GiB"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 10737418240
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgres.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "edge_unhealthy_hosts" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-edge-unhealthy-hosts"
  alarm_description   = "Metis ALB target group reported unhealthy ECS edge tasks"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "UnHealthyHostCount"
  namespace           = "AWS/ApplicationELB"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    TargetGroup  = aws_lb_target_group.edge.arn_suffix
    LoadBalancer = aws_lb.metis.arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_freeable_memory_low" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-rds-freeable-memory-low"
  alarm_description   = "Metis RDS PostgreSQL freeable memory dropped below 256 MiB"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 3
  metric_name         = "FreeableMemory"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 268435456
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgres.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_connections_high" {
  count               = var.enable_cloudwatch_alarms ? 1 : 0
  alarm_name          = "${local.name_prefix}-rds-connections-high"
  alarm_description   = "Metis RDS PostgreSQL database connections exceeded threshold"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "DatabaseConnections"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.postgres.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "worker_running_tasks_low" {
  count               = var.enable_cloudwatch_alarms && var.enable_application ? 1 : 0
  alarm_name          = "${local.name_prefix}-worker-running-tasks-low"
  alarm_description   = "Metis ECS worker running task count dropped below configured desired floor"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 3
  metric_name         = "RunningTaskCount"
  namespace           = "ECS/ContainerInsights"
  period              = 60
  statistic           = "Minimum"
  threshold           = var.worker_desired_count
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    ClusterName = aws_ecs_cluster.metis.name
    ServiceName = aws_ecs_service.worker[0].name
  }
}

resource "aws_cloudwatch_metric_alarm" "pipeline" {
  for_each = var.enable_cloudwatch_alarms && var.enable_application ? {
    authenticated-ingest = {
      metric      = "AuthenticatedIngestReady"
      comparison  = "LessThanThreshold"
      statistic   = "Minimum"
      threshold   = 1
      description = "Metis could not reach the ingest transport or verify an ingest key."
    }
    dashboard = {
      metric      = "DashboardReady"
      comparison  = "LessThanThreshold"
      statistic   = "Minimum"
      threshold   = 1
      description = "Metis dashboard could not query PostgreSQL."
    }
    worker-offset-sample = {
      metric      = "WorkerOffsetSampleReady"
      comparison  = "LessThanThreshold"
      statistic   = "Minimum"
      threshold   = 1
      description = "Metis worker could not sample broker offsets."
    }
    worker-stalled = {
      metric      = "WorkerStalledSeconds"
      comparison  = "GreaterThanOrEqualToThreshold"
      statistic   = "Maximum"
      threshold   = var.worker_backlog_stall_seconds
      description = "A Metis partition has backlog and its committed offset has stopped advancing."
    }
    worker-retention-gap = {
      metric      = "WorkerRetentionGapDetected"
      comparison  = "GreaterThanOrEqualToThreshold"
      statistic   = "Maximum"
      threshold   = 1
      description = "A Metis worker detected broker offsets unavailable before its resume point."
    }
  } : {}

  alarm_name          = "${local.name_prefix}-${each.key}"
  alarm_description   = each.value.description
  comparison_operator = each.value.comparison
  evaluation_periods  = each.key == "worker-retention-gap" ? 1 : 3
  datapoints_to_alarm = each.key == "worker-retention-gap" ? 1 : 2
  metric_name         = each.value.metric
  namespace           = "Metis/Pipeline"
  period              = 60
  statistic           = each.value.statistic
  threshold           = each.value.threshold
  treat_missing_data  = lookup({ worker-stalled = "missing", worker-retention-gap = "notBreaching" }, each.key, "breaching")
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    Deployment = local.name_prefix
  }
}

resource "aws_cloudwatch_metric_alarm" "db_maintenance_failed_invocations" {
  count               = var.enable_cloudwatch_alarms && local.enable_maintenance ? 1 : 0
  alarm_name          = "${local.name_prefix}-db-maintenance-failed-invocations"
  alarm_description   = "Metis EventBridge scheduled database maintenance reported failed invocations"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "FailedInvocations"
  namespace           = "AWS/Events"
  period              = 300
  statistic           = "Sum"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.db_maintenance[0].name
  }
}
