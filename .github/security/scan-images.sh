#!/usr/bin/env bash
set -euo pipefail

trivy=ghcr.io/aquasecurity/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb
workdir=$1
app_image=${METIS_IMAGE_UNDER_TEST:-metis:ci}
policy=${METIS_ENFORCE_IMAGE_POLICY:-none}
if [[ "$policy" != none && "$policy" != app && "$policy" != all ]]; then
  echo 'Image policy must be none, app, or all' >&2
  exit 2
fi
mkdir -p "$workdir"
scanner=(docker run --rm -v "$workdir:/work" "$trivy" --cache-dir /work/cache)

"${scanner[@]}" image --download-db-only --no-progress
images=("$app_image")
case ${2:-} in
  --app-only) ;;
  "")
    service_images=$(docker compose --profile diagnostics config --images | sort -u)
    while IFS= read -r service; do
      if [[ -n "$service" ]]; then
        images+=("$service")
      fi
    done < <(awk '$1 == "image:" {print $2}' docker-compose.caddy.yml)
    while IFS= read -r service; do
      if [[ -n "$service" && "$service" != metis-app:latest && "$service" != "$app_image" ]]; then
        images+=("$service")
      fi
    done <<< "$service_images"
    ;;
  *)
    echo 'Usage: scan-images.sh WORKDIR [--app-only]' >&2
    exit 2
    ;;
esac

scan_failed=0
for image in "${images[@]}"; do
  if [[ "$image" != "$app_image" ]]; then
    docker pull "$image"
  fi
  docker image save -o "$workdir/image.tar" "$image"
  printf 'Scanning %s\n' "$image"
  "${scanner[@]}" image --input /work/image.tar --skip-db-update --no-progress \
    --scanners vuln,secret --image-config-scanners secret --format json --output /work/scan.json

  enforce=false
  if [[ "$policy" == all || ( "$policy" == app && "$image" == "$app_image" ) ]]; then
    enforce=true
  fi
  if ! python3 - "$workdir/scan.json" "$enforce" <<'PY'
import json
import sys
from collections import Counter
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text())
enforce = sys.argv[2] == "true"
counts = Counter()
fixable = set()
secret_count = 0
for result in report.get("Results") or ():
    for vulnerability in result.get("Vulnerabilities") or ():
        severity = vulnerability["Severity"]
        counts[severity] += 1
        if severity in {"HIGH", "CRITICAL"} and vulnerability.get("FixedVersion"):
            fixable.add((
                severity, vulnerability["VulnerabilityID"], vulnerability["PkgName"],
                vulnerability["InstalledVersion"], vulnerability["FixedVersion"],
            ))
    for secret in result.get("Secrets") or ():
        secret_count += 1
        print(f"Image secret finding: {secret['RuleID']} (line {secret['StartLine']})")

print("Package matches:", dict(counts))
print(f"High or critical package matches with a reported fix: {len(fixable)}")
for severity, identifier, package, version, fixed in sorted(fixable):
    print(f"{severity} {identifier} {package} {version}; fixed in {fixed}")
raise SystemExit(bool(secret_count or (enforce and fixable)))
PY
  then
    scan_failed=1
  fi

  if [[ "$image" == "$app_image" ]]; then
    "${scanner[@]}" image --input /work/image.tar --skip-db-update --no-progress \
      --format cyclonedx --output /work/metis.cdx.json
  fi
  rm -- "$workdir/image.tar" "$workdir/scan.json"
done

exit "$scan_failed"
