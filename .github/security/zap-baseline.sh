#!/usr/bin/env bash
set -euo pipefail

postgres=postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d
zap=ghcr.io/zaproxy/zaproxy:stable@sha256:9624669db72f54d86c4b46a7064518bd9bf79d8c61a4c31befa9923489f328af
network=metis-passive-scan
database=metis-passive-db
app=metis-passive-app
app_image=${METIS_IMAGE_UNDER_TEST:-metis:ci}
cleanup() {
  docker rm -f -v "$app" "$database" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
}
docker pull "$postgres"
docker pull "$zap"
docker network create --internal "$network"
trap cleanup EXIT
docker run -d --network "$network" --name "$database" \
  -e POSTGRES_USER=metis -e POSTGRES_PASSWORD=synthetic-test -e POSTGRES_DB=metis "$postgres"
for attempt in {1..45}; do
  if docker exec "$database" pg_isready -h 127.0.0.1 -U metis -d metis; then
    break
  fi
  if [[ "$attempt" == 45 ]]; then
    echo 'Disposable PostgreSQL instance did not become ready' >&2
    exit 1
  fi
  sleep 1
done

docker run -d --network "$network" --name "$app" --cap-drop ALL --read-only \
  --security-opt no-new-privileges:true --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
  -e DATABASE_URL="postgresql://metis:synthetic-test@$database:5432/metis" \
  -e DEPLOYMENT_MODE=local -e AUTH_MODE=none -e INGEST_BACKEND=memory \
  "$app_image"

for attempt in {1..45}; do
  if docker exec "$app" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" >/dev/null 2>&1; then
    break
  fi
  if [[ "$attempt" == 45 ]]; then
    docker logs "$app"
    echo 'Disposable Metis instance did not become ready' >&2
    exit 1
  fi
  sleep 1
done

docker exec "$app" python -c "import urllib.request; response = urllib.request.urlopen('http://127.0.0.1:8000/', timeout=2); assert response.status == 200 and response.headers.get_content_type() == 'text/html'"
docker run --rm --network "container:$app" \
  --tmpfs /zap/wrk:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700 \
  -v "$PWD/.github/security/zap-baseline.tsv:/tmp/metis-zap-baseline.tsv:ro" "$zap" \
  zap-baseline.py -t http://127.0.0.1:8000 -c /tmp/metis-zap-baseline.tsv -m 1 -I -s
