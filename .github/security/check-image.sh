#!/usr/bin/env bash
set -euo pipefail

# Both checks read the same built image. Wait for both so a failure in either
# check blocks publication and the disposable scan network is cleaned up.
bash .github/security/scan-images.sh "$RUNNER_TEMP/metis-images" &
scan=$!
bash .github/security/zap-baseline.sh &
baseline=$!
status=0
wait "$scan" || { echo "::error::Image scan or SBOM generation failed"; status=1; }
wait "$baseline" || { echo "::error::ZAP passive baseline failed"; status=1; }
exit "$status"
