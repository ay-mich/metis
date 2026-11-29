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
  name         = "postgres:16-alpine"
  keep_locally = true
}

resource "docker_image" "redpanda" {
  name         = "docker.redpanda.com/redpandadata/redpanda:v24.3.6"
  keep_locally = true
}

resource "docker_image" "redpanda_console" {
  name         = "docker.redpanda.com/redpandadata/console:v2.8.4"
  keep_locally = true
}

resource "docker_container" "postgres" {
  name    = "metis-postgres"
  image   = docker_image.postgres.image_id
  restart = "unless-stopped"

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
    test         = ["CMD-SHELL", "pg_isready -U ${var.postgres_user} -d ${var.postgres_db}"]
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
  name    = "metis-redpanda"
  image   = docker_image.redpanda.image_id
  restart = "unless-stopped"

  command = [
    "redpanda",
    "start",
    "--kafka-addr", "internal://0.0.0.0:9092,external://0.0.0.0:19092",
    "--advertise-kafka-addr", "internal://metis-redpanda:9092,external://localhost:${var.redpanda_external_port}",
    "--pandaproxy-addr", "internal://0.0.0.0:8082,external://0.0.0.0:18082",
    "--advertise-pandaproxy-addr", "internal://metis-redpanda:8082,external://localhost:18082",
    "--schema-registry-addr", "internal://0.0.0.0:8081,external://0.0.0.0:18081",
    "--rpc-addr", "metis-redpanda:33145",
    "--advertise-rpc-addr", "metis-redpanda:33145",
    "--mode", "dev-container",
    "--smp", "1",
    "--default-log-level=warn",
  ]

  ports {
    ip       = var.bind_address
    internal = 19092
    external = var.redpanda_external_port
  }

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
  name    = "metis-redpanda-console"
  image   = docker_image.redpanda_console.image_id
  restart = "unless-stopped"

  depends_on = [docker_container.redpanda]

  env = [
    "KAFKA_BROKERS=metis-redpanda:9092",
    "REDPANDA_ADMINAPI_ENABLED=true",
    "REDPANDA_ADMINAPI_URLS=http://metis-redpanda:9644",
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
  name    = "metis-edge"
  image   = var.metis_image
  restart = "unless-stopped"

  depends_on = [
    docker_container.postgres,
    docker_container.redpanda,
  ]

  env = [
    "DATABASE_URL=${local.database_url}",
    "INGEST_BACKEND=redpanda",
    "METIS_RUN_MODE=edge",
    "KAFKA_BOOTSTRAP_SERVERS=metis-redpanda:9092",
    "KAFKA_EVENTS_TOPIC=${var.events_topic}",
    "KAFKA_DLQ_TOPIC=${var.dlq_topic}",
    "KAFKA_CONSUMER_GROUP=metis-ingest-workers",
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
  count   = var.worker_replicas
  name    = "metis-worker-${count.index + 1}"
  image   = var.metis_image
  restart = "unless-stopped"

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
    "INGEST_BACKEND=redpanda",
    "METIS_RUN_MODE=worker",
    "WORKER_HEALTH_PORT=8001",
    "KAFKA_STREAM_ID=local",
    "KAFKA_BOOTSTRAP_SERVERS=metis-redpanda:9092",
    "KAFKA_EVENTS_TOPIC=${var.events_topic}",
    "KAFKA_DLQ_TOPIC=${var.dlq_topic}",
    "KAFKA_CONSUMER_GROUP=metis-ingest-workers",
  ]

  networks_advanced {
    name = docker_network.metis.name
  }
}
