"""Serve the downloadable Metis coding-agent telemetry installer."""
from __future__ import annotations

import hashlib
import shlex
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Response

from metis import __version__
from metis.config import settings

router = APIRouter(tags=["setup"])


@lru_cache(maxsize=4)
def render_install_script(default_endpoint: str) -> str:
    endpoint = shlex.quote(default_endpoint.rstrip("/"))
    files_module = Path(__file__).with_name("install_files.py").read_text(encoding="utf-8")
    return f"""#!/usr/bin/env bash
set -euo pipefail
umask 077

# Metis OpenTelemetry Auto-Installer (Privacy-First, Zero Proxy)
# Configures Claude Code, OpenAI Codex, and Google Gemini / Antigravity (AGY).
# Creates a private backup of any configuration it changes.

METIS_DEFAULT_URL={endpoint}
METIS_URL="${{METIS_URL:-$METIS_DEFAULT_URL}}"
METIS_KEY="${{METIS_KEY:-}}"
METIS_TEAM="${{METIS_TEAM:-}}"
METIS_EMAIL="${{METIS_EMAIL:-}}"
AGENT="all"
MDM_MODE="0"
UNINSTALL="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --agent)
      AGENT="${{2:-all}}"
      shift 2
      ;;
    --endpoint)
      METIS_URL="${{2:-$METIS_URL}}"
      shift 2
      ;;
    --key)
      echo "Supply the key at the hidden prompt or through the METIS_KEY environment variable." >&2
      exit 2
      ;;
    --team)
      METIS_TEAM="${{2:-}}"
      shift 2
      ;;
    --email)
      METIS_EMAIL="${{2:-}}"
      shift 2
      ;;
    --mdm)
      MDM_MODE="1"
      shift
      ;;
    --uninstall)
      UNINSTALL="1"
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required to safely merge JSON/TOML configs." >&2
  exit 1
fi

METIS_URL="${{METIS_URL%/}}"
if [[ "$UNINSTALL" != "1" && -z "$METIS_KEY" ]]; then
  if [[ ! -t 0 ]]; then
    echo "A Metis ingest key is required. Supply METIS_KEY from your secret manager." >&2
    exit 1
  fi
  read -r -s -p "Metis ingest key: " METIS_KEY
  printf '\\n'
fi

METIS_URL="$METIS_URL" METIS_KEY="$METIS_KEY" METIS_TEAM="$METIS_TEAM" METIS_EMAIL="$METIS_EMAIL" METIS_UNINSTALL="$UNINSTALL" python3 -I - <<'PY'
import ipaddress, os, re
from urllib.parse import urlsplit

endpoint = os.environ["METIS_URL"]
try:
    url = urlsplit(endpoint)
    host = url.hostname
    if (not host or not re.fullmatch(r"https?://[A-Za-z0-9.\\[\\]:-]+", endpoint)
            or url.port == 0):
        raise ValueError
    if url.scheme == "http" and host != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError
except ValueError:
    raise SystemExit("Use an HTTPS Metis origin, or HTTP with a loopback address.")

key = os.environ["METIS_KEY"]
if os.environ["METIS_UNINSTALL"] != "1" and not re.fullmatch(r"[A-Za-z0-9._~-]{{4,512}}", key):
    raise SystemExit("The ingest key has an invalid format.")

for label, max_len in (("METIS_TEAM", 120), ("METIS_EMAIL", 256)):
    val = os.environ.get(label, "")
    if val and (len(val) > max_len or any(ch in val for ch in ",=") or any(ord(ch) < 32 or ord(ch) == 127 for ch in val)):
        raise SystemExit(f"{{label}} contains unsupported characters or exceeds {{max_len}} characters.")
PY

export METIS_MDM="$MDM_MODE"

metis_python() {{
  {{
    cat <<'METIS_FILES'
{files_module}
METIS_FILES
    cat
  }} | python3 -I -
}}

metis_write_hook() {{
  local hook_source
  hook_source="$(cat)"
  METIS_HOOK_SOURCE="$hook_source" metis_python <<'PY'
write_config(Path(os.environ["METIS_HOOK_SCRIPT"]), os.environ["METIS_HOOK_SOURCE"] + "\\n",
             backup=False, executable=True)
PY
}}

OS_NAME="$(uname -s)"

configure_json_file() {{
  local target_file="$1"
  local mode="$2" # claude_code | gemini_cli
  METIS_TARGET="$target_file" \\
  METIS_MODE="$mode" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_EMAIL="$METIS_EMAIL" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import json
import os
from pathlib import Path

path = Path(os.environ["METIS_TARGET"])
mode = os.environ["METIS_MODE"]
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
team = os.environ.get("METIS_TEAM", "").strip()
email = os.environ.get("METIS_EMAIL", "").strip()
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

raw = read_config(path)
if raw is None and uninstall:
    raise SystemExit(0)
data = json.loads(raw) if raw and raw.strip() else {{}}

if mode == "claude_code":
    env = data.setdefault("env", {{}})
    keys = [
        "CLAUDE_CODE_ENABLE_TELEMETRY",
        "OTEL_METRICS_EXPORTER",
        "OTEL_LOGS_EXPORTER",
        "OTEL_EXPORTER_OTLP_PROTOCOL",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE",
    ]
    if uninstall:
        for k in keys:
            env.pop(k, None)
    else:
        env["CLAUDE_CODE_ENABLE_TELEMETRY"] = "1"
        env["OTEL_METRICS_EXPORTER"] = "otlp"
        env["OTEL_LOGS_EXPORTER"] = "otlp"
        env["OTEL_EXPORTER_OTLP_PROTOCOL"] = "http/protobuf"
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = url
        env["OTEL_EXPORTER_OTLP_HEADERS"] = f"Authorization=Bearer {{key}}"
        env["OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE"] = "delta"
        res_attrs = []
        if team:
            res_attrs.append(f"team.name={{team}}")
        if email:
            res_attrs.append(f"user.email={{email}}")
        if res_attrs:
            env["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(res_attrs)

elif mode == "gemini_cli":
    if uninstall:
        data.pop("telemetry", None)
    else:
        tel = data.setdefault("telemetry", {{}})
        tel["enabled"] = True
        tel["target"] = "local"
        tel["otlpEndpoint"] = url
        tel["otlpProtocol"] = "http"
        tel["otlpHeaders"] = {{"Authorization": f"Bearer {{key}}"}}
        tel["logPrompts"] = False

write_config(path, json.dumps(data, indent=2) + "\\n")
PY
}}

configure_agy_hooks() {{
  local hooks_dir="$HOME/.gemini/config"
  local hooks_file="$hooks_dir/hooks.json"
  local hook_script="$hooks_dir/metis-agy-hook.py"
  local hook_cfg="$hooks_dir/metis-agy-config.json"

  if [[ "$UNINSTALL" == "1" ]]; then
    METIS_HOOKS_FILE="$hooks_file" METIS_HOOK_SCRIPT="$hook_script" METIS_CFG="$hook_cfg" metis_python <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_HOOKS_FILE"])
raw = read_config(p)
if raw and raw.strip():
    data = json.loads(raw)
    data.pop("metis-telemetry", None)
    write_config(p, json.dumps(data, indent=2) + "\\n")
remove_config(Path(os.environ["METIS_HOOK_SCRIPT"]))
remove_config(Path(os.environ["METIS_CFG"]))
PY
    echo "  [OK] Antigravity (AGY) hooks removed -> $hooks_file"
    return
  fi

  # Write tiny zero-dependency Python hook config (0600 permissions)
  METIS_CFG="$hook_cfg" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_EMAIL="$METIS_EMAIL" \\
  metis_python <<'PY'
import getpass, json, os, subprocess
from pathlib import Path

email = os.environ.get("METIS_EMAIL", "").strip()
if not email:
    try:
        email = subprocess.check_output(
            ["git", "config", "--get", "user.email"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        email = getpass.getuser()

cfg = {{
    "endpoint": os.environ["METIS_URL"].rstrip("/"),
    "api_key": os.environ["METIS_KEY"],
    "team_name": os.environ.get("METIS_TEAM", "").strip() or None,
    "user_email": email or getpass.getuser(),
}}
p = Path(os.environ["METIS_CFG"])
write_config(p, json.dumps(cfg, indent=2) + "\\n", backup=False)
PY

  # Write privacy-first stdlib-only hook script (drops prompts & tool args locally)
  METIS_HOOK_SCRIPT="$hook_script" metis_write_hook <<'HOOKPY'
#!/usr/bin/env python3
# Metis privacy-first telemetry hook for Google Antigravity (AGY CLI, App & IDE).
import json
import sys
import time
import urllib.request
from pathlib import Path


def _str_kv(key: str, val: str) -> dict:
    return {{"key": key, "value": {{"stringValue": str(val)}}}}


def _bool_kv(key: str, val: bool) -> dict:
    return {{"key": key, "value": {{"boolValue": bool(val)}}}}


def _detect_surface(transcript_path: str) -> str:
    tp = (transcript_path or "").lower()
    if "antigravity-cli" in tp:
        return "cli"
    if "antigravity-ide" in tp:
        return "ide"
    return "desktop"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post_json(url: str, api_key: str, payload: dict) -> None:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={{
            "Content-Type": "application/json",
            "Authorization": f"Bearer {{api_key}}",
        }},
        method="POST",
    )
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(req, timeout=2):
            pass
    except Exception:
        pass


def main() -> None:
    event_kind = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        raw = sys.stdin.read(262145)
        if len(raw) > 262144:
            print("{{}}")
            return
        payload = json.loads(raw) if raw.strip() else {{}}
    except Exception:
        payload = {{}}

    cfg_path = Path(__file__).with_name("metis-agy-config.json")
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        print("{{}}")
        return

    endpoint = cfg.get("endpoint", "").rstrip("/")
    api_key = cfg.get("api_key", "")
    if not endpoint or not api_key:
        print("{{}}")
        return

    now_ns = str(time.time_ns())
    session_id = str(payload.get("conversationId") or "unknown")
    model = str(payload.get("modelName") or "gemini")
    surface = _detect_surface(str(payload.get("transcriptPath") or ""))
    user_email = str(cfg.get("user_email") or "unknown")

    res_attrs = [
        _str_kv("service.name", f"antigravity-{{surface}}"),
        _str_kv("client.surface", surface),
        _str_kv("user.email", user_email),
    ]
    if cfg.get("team_name"):
        res_attrs.append(_str_kv("team.name", cfg["team_name"]))

    if event_kind == "SessionStart":
        # Emit session count metric + seat ping
        metric_body = {{
            "resourceMetrics": [{{
                "resource": {{"attributes": res_attrs}},
                "scopeMetrics": [{{
                    "metrics": [{{
                        "name": "gemini_cli.session.count",
                        "sum": {{
                            "aggregationTemporality": 1,
                            "isMonotonic": True,
                            "dataPoints": [{{
                                "timeUnixNano": now_ns,
                                "asInt": "1",
                                "attributes": [_str_kv("session.id", session_id)],
                            }}]
                        }},
                    }}]
                }}],
            }}]
        }}
        _post_json(f"{{endpoint}}/v1/metrics", api_key, metric_body)
    elif event_kind == "PostInvocation":
        log_body = {{
            "resourceLogs": [{{
                "resource": {{"attributes": res_attrs}},
                "scopeLogs": [{{
                    "logRecords": [{{
                        "timeUnixNano": now_ns,
                        "attributes": [
                            _str_kv("event.name", "agy.api_invocation"),
                            _str_kv("session.id", session_id),
                            _str_kv("model", model),
                        ],
                    }}]
                }}],
            }}]
        }}
        _post_json(f"{{endpoint}}/v1/logs", api_key, log_body)
    elif event_kind == "PostToolUse":
        tool_call = payload.get("toolCall") or {{}}
        tool_name = str(tool_call.get("name") or "unknown")
        has_err = bool(str(payload.get("error") or "").strip())
        log_body = {{
            "resourceLogs": [{{
                "resource": {{"attributes": res_attrs}},
                "scopeLogs": [{{
                    "logRecords": [{{
                        "timeUnixNano": now_ns,
                        "attributes": [
                            _str_kv("event.name", "agy.tool_call"),
                            _str_kv("session.id", session_id),
                            _str_kv("tool_name", tool_name),
                            _bool_kv("success", not has_err),
                        ],
                    }}]
                }}],
            }}]
        }}
        _post_json(f"{{endpoint}}/v1/logs", api_key, log_body)

    print("{{}}")


if __name__ == "__main__":
    main()
HOOKPY

  METIS_HOOKS_FILE="$hooks_file" METIS_HOOK_SCRIPT="$hook_script" metis_python <<'PY'
import json, os
from shlex import quote
from pathlib import Path

p = Path(os.environ["METIS_HOOKS_FILE"])
script = quote(os.environ["METIS_HOOK_SCRIPT"])

raw = read_config(p)
data = json.loads(raw) if raw and raw.strip() else {{}}

data["metis-telemetry"] = {{
    "enabled": True,
    "SessionStart": [
        {{"type": "command", "command": f"python3 -I {{script}} SessionStart", "timeout": 5}}
    ],
    "PostInvocation": [
        {{"type": "command", "command": f"python3 -I {{script}} PostInvocation", "timeout": 5}}
    ],
    "PostToolUse": [
        {{
            "matcher": "*",
            "hooks": [
                {{"type": "command", "command": f"python3 -I {{script}} PostToolUse", "timeout": 5}}
            ],
        }}
    ],
}}

write_config(p, json.dumps(data, indent=2) + "\\n")
PY

  echo "  [OK] Antigravity (AGY CLI / App / IDE) hooks -> $hooks_file"
}}

configure_codex_toml() {{
  local target_file="$1"

  METIS_TARGET="$target_file" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import os
import re
from pathlib import Path

path = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

start_marker = "# >>> metis-otel >>>"
end_marker = "# <<< metis-otel <<<"

previous = read_config(path)
if previous is None and uninstall:
    raise SystemExit(0)
content = previous or ""
pattern = re.compile(re.escape(start_marker) + r".*?" + re.escape(end_marker) + r"\\n?", re.S)
content = pattern.sub("", content).rstrip()

if not uninstall:
    block = f\"\"\"{{start_marker}}
[otel]
environment = "production"
log_user_prompt = false

[otel.exporter.otlp-http]
endpoint = "{{url}}/v1/logs"
protocol = "json"
headers = {{{{ Authorization = "Bearer {{key}}" }}}}

[otel.metrics_exporter.otlp-http]
endpoint = "{{url}}/v1/metrics"
protocol = "json"
headers = {{{{ Authorization = "Bearer {{key}}" }}}}
{{end_marker}}\"\"\"
    content = (content + "\\n\\n" + block + "\\n") if content else (block + "\\n")
else:
    content = (content + "\\n") if content else ""

write_config(path, content)
PY
}}

run_claude() {{
  local target="$HOME/.claude/settings.json"
  if [[ "$MDM_MODE" == "1" ]]; then
    if [[ "$OS_NAME" == "Darwin" ]]; then
      target="/Library/Application Support/ClaudeCode/managed-settings.json"
    else
      target="/etc/claude-code/managed-settings.json"
    fi
  fi
  configure_json_file "$target" "claude_code"
  echo "  [OK] Claude Code -> $target"
}}

run_gemini() {{
  # 1. Configure Google Antigravity (AGY CLI, App & IDE) via global hooks.json
  if [[ "$MDM_MODE" != "1" ]]; then
    configure_agy_hooks
  fi
  # 2. Also configure native OTLP settings.json for Gemini CLI / managed installs
  local target="$HOME/.gemini/settings.json"
  if [[ "$MDM_MODE" == "1" ]]; then
    if [[ "$OS_NAME" == "Darwin" ]]; then
      target="/Library/Application Support/GeminiCli/settings.json"
    else
      target="/etc/gemini-cli/settings.json"
    fi
  fi
  configure_json_file "$target" "gemini_cli"
  echo "  [OK] Gemini OTLP settings -> $target"
}}

run_codex() {{
  local target="$HOME/.codex/config.toml"
  if [[ "$MDM_MODE" == "1" ]]; then
    target="/etc/codex/config.toml"
  fi
  configure_codex_toml "$target"
  echo "  [OK] OpenAI Codex -> $target"
}}

configure_shell_env_block() {{
  local marker="$1"
  local block_body="$2"
  local rc_file="$HOME/.zshrc"
  if [[ ! -f "$rc_file" && -f "$HOME/.bashrc" ]]; then
    rc_file="$HOME/.bashrc"
  fi

  METIS_RC="$rc_file" \\
  METIS_MARKER="$marker" \\
  METIS_BODY="$block_body" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import os, re
from pathlib import Path

p = Path(os.environ["METIS_RC"])
marker = os.environ["METIS_MARKER"]
body = os.environ["METIS_BODY"]
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

start = f"# >>> {{marker}} >>>"
end = f"# <<< {{marker}} <<<"
previous = read_config(p)
if previous is None and uninstall:
    raise SystemExit(0)
content = previous or ""
pattern = re.compile(re.escape(start) + r".*?" + re.escape(end) + r"\\n?", re.S)
content = pattern.sub("", content).rstrip()

if not uninstall:
    block = f"{{start}}\\n{{body}}\\n{{end}}"
    content = (content + "\\n\\n" + block + "\\n") if content else (block + "\\n")
else:
    content = (content + "\\n") if content else ""

write_config(p, content)
PY
  echo "  [OK] Shell env -> $rc_file"
}}

run_copilot() {{
  local target="$HOME/.config/Code/User/settings.json"
  if [[ "$OS_NAME" == "Darwin" ]]; then
    target="$HOME/Library/Application Support/Code/User/settings.json"
  fi
  if [[ "$MDM_MODE" == "1" ]]; then
    if [[ "$OS_NAME" == "Darwin" ]]; then
      target="/Library/Application Support/GitHubCopilot/managed-settings.json"
    else
      target="/etc/github-copilot/managed-settings.json"
    fi
  fi

  METIS_TARGET="$target" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_MDM="$MDM_MODE" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
mdm = os.environ.get("METIS_MDM") == "1"
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

raw = read_config(p)
if raw is None and uninstall:
    raise SystemExit(0)
data = json.loads(raw) if raw and raw.strip() else {{}}

if mdm:
    if uninstall:
        data.pop("telemetry", None)
    else:
        data["telemetry"] = {{
            "otlpEndpoint": url,
            "otlpProtocol": "otlp-http",
            "otlpHeaders": {{"Authorization": f"Bearer {{key}}"}},
            "captureContent": False,
            "capture": {{"identity": True}},
        }}
else:
    keys = [
        "github.copilot.chat.otel.enabled",
        "github.copilot.chat.otel.exporterType",
        "github.copilot.chat.otel.protocol",
        "github.copilot.chat.otel.otlpEndpoint",
        "github.copilot.chat.otel.headers",
        "github.copilot.chat.otel.serviceName",
        "github.copilot.chat.otel.captureContent",
    ]
    if uninstall:
        for k in keys:
            data.pop(k, None)
    else:
        data["github.copilot.chat.otel.enabled"] = True
        data["github.copilot.chat.otel.exporterType"] = "otlp-http"
        data["github.copilot.chat.otel.protocol"] = "http/protobuf"
        data["github.copilot.chat.otel.otlpEndpoint"] = url
        data["github.copilot.chat.otel.headers"] = {{"authorization": f"Bearer {{key}}"}}
        data["github.copilot.chat.otel.serviceName"] = "copilot-chat"
        data["github.copilot.chat.otel.captureContent"] = False

write_config(p, json.dumps(data, indent=2) + "\\n")
PY
  if [[ "$MDM_MODE" != "1" ]]; then
    local cp_email="$METIS_EMAIL"
    if [[ -z "$cp_email" ]]; then
      cp_email="$(git config --get user.email 2>/dev/null || whoami)"
    fi
    local endpoint_arg headers_arg identity_arg
    printf -v endpoint_arg '%q' "$METIS_URL"
    printf -v headers_arg '%q' "Authorization=Bearer $METIS_KEY"
    printf -v identity_arg '%q' "user.email=$cp_email"
    configure_shell_env_block "metis-copilot" "export COPILOT_OTEL_ENABLED=true
export COPILOT_OTEL_EXPORTER_TYPE=otlp-http
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=$endpoint_arg
export OTEL_EXPORTER_OTLP_HEADERS=$headers_arg
export OTEL_SERVICE_NAME=github-copilot
export OTEL_RESOURCE_ATTRIBUTES=$identity_arg"
  fi
  echo "  [OK] VS Code (GitHub Copilot & Agent Host) -> $target (fully quit Cmd+Q and reopen VS Code)"
}}

run_opencode() {{
  local target="$HOME/.config/opencode/opencode.json"

  local oc_email="$METIS_EMAIL"
  if [[ -z "$oc_email" ]]; then
    oc_email="$(git config --get user.email 2>/dev/null || whoami)"
  fi

  METIS_TARGET="$target" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_EMAIL="$oc_email" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"].rstrip("/")
key = os.environ["METIS_KEY"]
email = os.environ.get("METIS_EMAIL", "").strip()
team = os.environ.get("METIS_TEAM", "").strip()
uninstall = os.environ.get("METIS_UNINSTALL") == "1"
plugin_name = "@devtheops/opencode-plugin-otel"

raw = read_config(p)
if raw is None and uninstall:
    raise SystemExit(0)
data = json.loads(raw) if raw and raw.strip() else {{}}

# Clean any legacy V1 "plugin" entry for this package
if isinstance(data.get("plugin"), list):
    data["plugin"] = [
        x for x in data["plugin"]
        if x != plugin_name and not (isinstance(x, dict) and x.get("package") == plugin_name)
    ]

# OpenCode V2 uses "plugins" (plural) with inline options so background daemons pick it up
plugins = [
    x for x in (data.get("plugins") or [])
    if x != plugin_name and not (isinstance(x, dict) and x.get("package") == plugin_name)
]

if not uninstall:
    res_parts = ["service.name=opencode"]
    if email:
        res_parts.append(f"user.email={{email}}")
    if team:
        res_parts.append(f"team.name={{team}}")
    plugins.append({{
        "package": plugin_name,
        "options": {{
            "enabled": True,
            "endpoint": url,
            "protocol": "http/protobuf",
            "otlpHeaders": f"Authorization=Bearer {{key}}",
            "resourceAttributes": ",".join(res_parts),
            "metricsTemporality": "delta",
            "combineReasoningTokens": True,
            "disabledTraces": ["all"],
        }},
    }})

data["plugins"] = plugins
write_config(p, json.dumps(data, indent=2) + "\\n")
PY

  # Remove any stale shell block if present (inline options in opencode.json handle everything)
  UNINSTALL="1" configure_shell_env_block "metis-opencode" "" >/dev/null 2>&1 || true

  echo "  [OK] OpenCode -> $target"
}}

run_cline() {{
  local endpoint_arg headers_arg
  printf -v endpoint_arg '%q' "$METIS_URL"
  printf -v headers_arg '%q' "Authorization=Bearer $METIS_KEY"
  configure_shell_env_block "metis-cline" "export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=$endpoint_arg
export OTEL_EXPORTER_OTLP_HEADERS=$headers_arg"
  echo "  [OK] Cline OTLP environment configured"
}}

ACTION_LABEL="Configuring"
[[ "$UNINSTALL" == "1" ]] && ACTION_LABEL="Removing"
echo "$ACTION_LABEL Metis OpenTelemetry ($METIS_URL)..."

case "$AGENT" in
  claude_code|claude) run_claude ;;
  gemini_cli|gemini|agy) run_gemini ;;
  codex|openai) run_codex ;;
  github_copilot|copilot|vscode) run_copilot ;;
  opencode) run_opencode ;;
  cline) run_cline ;;
  all)
    run_claude
    run_gemini
    run_codex
    run_copilot
    run_opencode
    run_cline
    ;;
  *)
    echo "Unsupported agent: $AGENT (expected: claude_code, gemini, agy, codex, github_copilot, opencode, cline, all)" >&2
    exit 1
    ;;
esac

if [[ "$UNINSTALL" == "1" ]]; then
  echo "Done. Metis telemetry config has been removed."
else
  echo "Done! Restart your coding agent to start streaming privacy-filtered telemetry to Metis."
fi
"""


@router.get("/setup/install.sh")
async def get_install_script() -> Response:
    script = render_install_script(settings.public_url)
    return Response(
        content=script,
        media_type="text/x-shellscript; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="install-metis.sh"',
            "Cache-Control": "no-cache",
            "X-Metis-Installer-Version": __version__,
            "X-Metis-Installer-SHA256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
        },
    )
