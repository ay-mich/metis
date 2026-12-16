#!/usr/bin/env bash
set -euo pipefail

# Only skip work for a narrow list of known inputs. Use the merge base parent
# and include both sides of renames. An incomplete checkout runs everything.
if [[ "$GITHUB_EVENT_NAME" != pull_request ]] || ! git cat-file -e 'HEAD^1^{commit}' 2>/dev/null; then
  exit 0
fi
git diff --name-only --no-renames -z HEAD^1 HEAD > "$RUNNER_TEMP/metis-paths"
docker=false
recovery=false
while IFS= read -r -d '' path; do
  case "$path" in
    README.md|CHANGELOG.md|AGENTS.md|SECURITY.md|CONTRIBUTING.md|CODE_OF_CONDUCT.md|docs/*.md|docs/images/*|frontend/tests/*) ;;
    frontend/*) docker=true ;;
    backend/tests/*|api/collections/*) recovery=true ;;
    *) docker=true; recovery=true; break ;;
  esac
done < "$RUNNER_TEMP/metis-paths"
printf 'docker=%s\nrecovery=%s\n' "$docker" "$recovery" >> "$GITHUB_OUTPUT"
