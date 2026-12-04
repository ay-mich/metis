locals {
  database_url = "postgresql://${var.postgres_user}:${urlencode(var.postgres_password)}@metis-postgres:5432/${var.postgres_db}"
}

resource "docker_network" "metis" {
  name = "metis-tf-net"
}

resource "docker_volume" "pgdata" {
  name = "metis_tf_pgdata"
}

resource "docker_volume" "redpanda" {
  name = "metis_tf_redpanda"
}

resource "docker_image" "postgres" {
  name         = "postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
  keep_locally = true
}

resource "docker_image" "redpanda" {
  name         = var.redpanda_image
  keep_locally = true
}

resource "docker_image" "redpanda_console" {
  count        = var.enable_console ? 1 : 0
  name         = "docker.redpanda.com/redpandadata/console:v3.15.0@sha256:aa055a971965606f89c00cc2367e38c95f93f0cb3a4ff96701cbb117af8e23f8"
  keep_locally = true
}

resource "docker_container" "postgres" {
  name          = "metis-postgres"
  image         = docker_image.postgres.image_id
  restart       = "unless-stopped"
  security_opts = ["no-new-privileges:true"]

  command = [
    "postgres",
    "-c", "shared_buffers=256MB",
    "-c", "effective_cache_size=768MB",
    "-c", "work_mem=16MB",
    "-c", "maintenance_work_mem=128MB",
    "-c", "random_page_cost=1.1",
    "-c", "effective_io_concurrency=200",
    "-c", "checkpoint_completion_target=0.9",
    "-c", "wal_compression=pglz",
    "-c", "autovacuum_vacuum_scale_factor=0.05",
    "-c", "autovacuum_analyze_scale_factor=0.02",
    "-c", "log_min_duration_statement=500",
    "-c", "idle_in_transaction_session_timeout=60000",
  ]

  env = [
    "POSTGRES_USER=${var.postgres_user}",
    "POSTGRES_PASSWORD=${var.postgres_password}",
    "POSTGRES_DB=${var.postgres_db}",
  ]

  volumes {
    volume_name    = docker_volume.pgdata.name
    container_path = "/var/lib/postgresql/data"
  }

  healthcheck {
    test         = ["CMD-SHELL", "pg_isready -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\""]
    interval     = "5s"
    timeout      = "5s"
    retries      = 10
    start_period = "5s"
  }

  networks_advanced {
    name = docker_network.metis.name
  }
}

resource "docker_container" "redpanda" {
  name          = "metis-redpanda"
  image         = docker_image.redpanda.image_id
  restart       = "unless-stopped"
  security_opts = ["no-new-privileges:true"]

  command = [
    "redpanda",
    "start",
    "--kafka-addr", "internal://0.0.0.0:9092",
    "--advertise-kafka-addr", "internal://metis-redpanda:9092",
    "--rpc-addr", "metis-redpanda:33145",
    "--advertise-rpc-addr", "metis-redpanda:33145",
    "--mode", "dev-container",
    "--smp", "1",
    "--default-log-level=warn",
  ]

  volumes {
    volume_name    = docker_volume.redpanda.name
    container_path = "/var/lib/redpanda/data"
  }

  healthcheck {
    test         = ["CMD-SHELL", "rpk cluster health | grep -E 'Healthy:.+true' || exit 1"]
    interval     = "5s"
    timeout      = "5s"
    retries      = 15
    start_period = "10s"
  }

  networks_advanced {
    name = docker_network.metis.name
  }
}

resource "docker_container" "redpanda_console" {
  count         = var.enable_console ? 1 : 0
  name          = "metis-redpanda-console"
  image         = docker_image.redpanda_console[0].image_id
  restart       = "unless-stopped"
  security_opts = ["no-new-privileges:true"]
  read_only     = true
  tmpfs         = { "/tmp" = "rw,noexec,nosuid,nodev,size=64m" }

  capabilities { drop = ["ALL"] }

  depends_on = [docker_container.redpanda]

  env = [
    "KAFKA_BROKERS=metis-redpanda:9092",
    "REDPANDA_ADMINAPI_ENABLED=false",
  ]

  ports {
    ip       = var.bind_address
    internal = 8080
    external = var.redpanda_console_port
  }

  networks_advanced {
    name = docker_network.metis.name
  }
}

resource "docker_container" "metis_edge" {
  name          = "metis-edge"
  image         = var.metis_image
  init          = true
  restart       = "unless-stopped"
  wait          = true
  wait_timeout  = 180
  security_opts = ["no-new-privileges:true"]
  read_only     = true
  tmpfs         = { "/tmp" = "rw,noexec,nosuid,nodev,size=64m" }

  capabilities { drop = ["ALL"] }

  healthcheck {
    test         = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
    interval     = "30s"
    timeout      = "5s"
    retries      = 3
    start_period = "15s"
  }

  depends_on = [
    docker_container.postgres,
    docker_container.redpanda,
  ]

  env = [
    "DATABASE_URL=${local.database_url}",
    "DEPLOYMENT_MODE=local",
    "INGEST_BACKEND=redpanda",
    "METIS_RUN_MODE=edge",
    "KAFKA_BOOTSTRAP_SERVERS=metis-redpanda:9092",
    "KAFKA_USAGE_TOPIC=${var.usage_topic}",
    "KAFKA_METRICS_TOPIC=${var.metrics_topic}",
    "KAFKA_CONTENT_TOPIC=${var.content_topic}",
    "KAFKA_DLQ_TOPIC=${var.dlq_topic}",
    "KAFKA_STREAM_ID=${var.kafka_stream_id}",
    "KAFKA_CONSUMER_GROUP=${var.kafka_consumer_group}",
    "PUBLIC_URL=${var.public_url}",
  ]

  ports {
    ip       = var.bind_address
    internal = 8000
    external = var.metis_port
  }

  networks_advanced {
    name = docker_network.metis.name
  }
}

resource "docker_container" "metis_worker" {
  count         = var.worker_replicas
  name          = "metis-worker-${count.index + 1}"
  image         = var.metis_image
  init          = true
  restart       = "unless-stopped"
  security_opts = ["no-new-privileges:true"]
  read_only     = true
  tmpfs         = { "/tmp" = "rw,noexec,nosuid,nodev,size=64m" }

  capabilities { drop = ["ALL"] }

  depends_on = [
    docker_container.postgres,
    docker_container.redpanda,
    docker_container.metis_edge,
  ]

  command = ["python", "-m", "metis.worker_main"]

  healthcheck {
    test         = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=2)"]
    interval     = "15s"
    timeout      = "5s"
    retries      = 3
    start_period = "15s"
  }

  env = [
    "DATABASE_URL=${local.database_url}",
    "DEPLOYMENT_MODE=local",
    "METIS_MANAGE_SCHEMA=false",
    "INGEST_BACKEND=redpanda",
    "METIS_RUN_MODE=worker",
    "WORKER_HEALTH_PORT=8001",
    "KAFKA_STREAM_ID=${var.kafka_stream_id}",
    "KAFKA_ADOPT_EXISTING_STREAM_TOPICS=${var.kafka_adopt_existing_stream_topics}",
    "KAFKA_BOOTSTRAP_SERVERS=metis-redpanda:9092",
    "KAFKA_USAGE_TOPIC=${var.usage_topic}",
    "KAFKA_METRICS_TOPIC=${var.metrics_topic}",
    "KAFKA_CONTENT_TOPIC=${var.content_topic}",
    "KAFKA_DLQ_TOPIC=${var.dlq_topic}",
    "KAFKA_CONSUMER_GROUP=${var.kafka_consumer_group}",
  ]

  networks_advanced {
    name = docker_network.metis.name
  }
}

moved {
  from = docker_image.redpanda_console
  to   = docker_image.redpanda_console[0]
}

moved {
  from = docker_container.redpanda_console
  to   = docker_container.redpanda_console[0]
}
