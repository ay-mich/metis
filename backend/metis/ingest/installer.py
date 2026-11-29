"""Serve an auditable, idempotent 1-line installer script for Metis coding agent telemetry.

Supports:
  - Individual developer install:
      curl -fsSL http://localhost:8000/setup/install.sh | METIS_KEY="mt_live_..." bash -s -- --agent gemini
  - Zero-touch MDM / IT fleet rollout (120+ engineers, no developer action):
      curl -fsSL https://metis.company.com/setup/install.sh | sudo METIS_KEY="mt_live_..." bash -s -- --agent claude_code --mdm
  - Clean uninstall:
      curl -fsSL http://localhost:8000/setup/install.sh | bash -s -- --agent all --uninstall
"""
from __future__ import annotations

from fastapi import APIRouter, Response

from metis.config import settings

router = APIRouter(tags=["setup"])


def render_install_script(default_endpoint: str) -> str:
    endpoint = default_endpoint.rstrip("/")
    return f"""#!/usr/bin/env bash
set -euo pipefail

# Metis OpenTelemetry Auto-Installer (Privacy-First, Zero Proxy)
# Configures Claude Code, OpenAI Codex, and Google Gemini / Antigravity (AGY).
# Creates a timestamped .bak backup before modifying any existing config file.

METIS_URL="${{METIS_URL:-{endpoint}}}"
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
      METIS_KEY="${{2:-}}"
      shift 2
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

METIS_URL="${{METIS_URL%/}}"

if [[ "$UNINSTALL" != "1" && -z "$METIS_KEY" ]]; then
  echo "Error: METIS_KEY is required." >&2
  echo "Usage: curl -fsSL $METIS_URL/setup/install.sh | METIS_KEY=\\"mt_live_...\\" bash -s -- --agent claude_code" >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required to safely merge JSON/TOML configs." >&2
  exit 1
fi

OS_NAME="$(uname -s)"

configure_json_file() {{
  local target_file="$1"
  local mode="$2" # claude_code | gemini_cli
  mkdir -p "$(dirname "$target_file")"
  if [[ -f "$target_file" ]]; then
    cp "$target_file" "${{target_file}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

  METIS_TARGET="$target_file" \\
  METIS_MODE="$mode" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_EMAIL="$METIS_EMAIL" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  python3 - <<'PY'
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

data = {{}}
if path.exists():
    raw = path.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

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

path.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
PY
}}

configure_agy_hooks() {{
  local hooks_dir="$HOME/.gemini/config"
  local hooks_file="$hooks_dir/hooks.json"
  local hook_script="$hooks_dir/metis-agy-hook.py"
  local hook_cfg="$hooks_dir/metis-agy-config.json"

  mkdir -p "$hooks_dir"

  if [[ "$UNINSTALL" == "1" ]]; then
    rm -f "$hook_script" "$hook_cfg"
    if [[ -f "$hooks_file" ]]; then
      cp "$hooks_file" "${{hooks_file}}.metis.bak.$(date +%Y%m%d%H%M%S)"
      METIS_HOOKS_FILE="$hooks_file" python3 - <<'PY'
import json, os
from pathlib import Path
p = Path(os.environ["METIS_HOOKS_FILE"])
raw = p.read_text(encoding="utf-8").strip()
if raw:
    data = json.loads(raw)
    data.pop("metis-telemetry", None)
    p.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
PY
    fi
    echo "  [OK] Antigravity (AGY) hooks removed -> $hooks_file"
    return
  fi

  # Write tiny zero-dependency Python hook config (0600 permissions)
  METIS_CFG="$hook_cfg" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_EMAIL="$METIS_EMAIL" \\
  python3 - <<'PY'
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
p.write_text(json.dumps(cfg, indent=2) + "\\n", encoding="utf-8")
os.chmod(p, 0o600)
PY

  # Write privacy-first stdlib-only hook script (drops prompts & tool args locally)
  cat > "$hook_script" <<'HOOKPY'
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
        with urllib.request.urlopen(req, timeout=2):
            pass
    except Exception:
        pass


def main() -> None:
    event_kind = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        raw = sys.stdin.read()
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
  chmod +x "$hook_script"

  if [[ -f "$hooks_file" ]]; then
    cp "$hooks_file" "${{hooks_file}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

  METIS_HOOKS_FILE="$hooks_file" METIS_HOOK_SCRIPT="$hook_script" python3 - <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_HOOKS_FILE"])
script = os.environ["METIS_HOOK_SCRIPT"]

data = {{}}
if p.exists():
    raw = p.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

data["metis-telemetry"] = {{
    "enabled": True,
    "SessionStart": [
        {{"type": "command", "command": f"python3 {{script}} SessionStart", "timeout": 5}}
    ],
    "PostInvocation": [
        {{"type": "command", "command": f"python3 {{script}} PostInvocation", "timeout": 5}}
    ],
    "PostToolUse": [
        {{
            "matcher": "*",
            "hooks": [
                {{"type": "command", "command": f"python3 {{script}} PostToolUse", "timeout": 5}}
            ],
        }}
    ],
}}

p.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
PY

  echo "  [OK] Antigravity (AGY CLI / App / IDE) hooks -> $hooks_file"
}}

configure_codex_toml() {{
  local target_file="$1"
  mkdir -p "$(dirname "$target_file")"
  if [[ -f "$target_file" ]]; then
    cp "$target_file" "${{target_file}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

  METIS_TARGET="$target_file" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  python3 - <<'PY'
import os
import re
from pathlib import Path

path = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

start_marker = "# >>> metis-otel >>>"
end_marker = "# <<< metis-otel <<<"

content = path.read_text(encoding="utf-8") if path.exists() else ""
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

path.write_text(content, encoding="utf-8")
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
  mkdir -p "$(dirname "$rc_file")"
  if [[ -f "$rc_file" ]]; then
    cp "$rc_file" "${{rc_file}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

  METIS_RC="$rc_file" \\
  METIS_MARKER="$marker" \\
  METIS_BODY="$block_body" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  python3 - <<'PY'
import os, re
from pathlib import Path

p = Path(os.environ["METIS_RC"])
marker = os.environ["METIS_MARKER"]
body = os.environ["METIS_BODY"]
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

start = f"# >>> {{marker}} >>>"
end = f"# <<< {{marker}} <<<"
content = p.read_text(encoding="utf-8") if p.exists() else ""
pattern = re.compile(re.escape(start) + r".*?" + re.escape(end) + r"\\n?", re.S)
content = pattern.sub("", content).rstrip()

if not uninstall:
    block = f"{{start}}\\n{{body}}\\n{{end}}"
    content = (content + "\\n\\n" + block + "\\n") if content else (block + "\\n")
else:
    content = (content + "\\n") if content else ""

p.write_text(content, encoding="utf-8")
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
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]]; then
    cp "$target" "${{target}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

  METIS_TARGET="$target" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_MDM="$MDM_MODE" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  python3 - <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
mdm = os.environ.get("METIS_MDM") == "1"
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

data = {{}}
if p.exists():
    raw = p.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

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

p.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
PY
  if [[ "$MDM_MODE" != "1" ]]; then
    local cp_email="$METIS_EMAIL"
    if [[ -z "$cp_email" ]]; then
      cp_email="$(git config --get user.email 2>/dev/null || whoami)"
    fi
    configure_shell_env_block "metis-copilot" "export COPILOT_OTEL_ENABLED=true
export COPILOT_OTEL_EXPORTER_TYPE=otlp-http
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=$METIS_URL
export OTEL_EXPORTER_OTLP_HEADERS=\\"Authorization=Bearer $METIS_KEY\\"
export OTEL_SERVICE_NAME=github-copilot
export OTEL_RESOURCE_ATTRIBUTES=\\"user.email=$cp_email\\""
  fi
  echo "  [OK] VS Code (GitHub Copilot & Agent Host) -> $target (fully quit Cmd+Q and reopen VS Code)"
}}

run_opencode() {{
  local target="$HOME/.config/opencode/opencode.json"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]]; then
    cp "$target" "${{target}}.metis.bak.$(date +%Y%m%d%H%M%S)"
  fi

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
  python3 - <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"].rstrip("/")
key = os.environ["METIS_KEY"]
email = os.environ.get("METIS_EMAIL", "").strip()
team = os.environ.get("METIS_TEAM", "").strip()
uninstall = os.environ.get("METIS_UNINSTALL") == "1"
plugin_name = "@devtheops/opencode-plugin-otel"

data = {{}}
if p.exists():
    raw = p.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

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
p.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
os.chmod(p, 0o600)
PY

  # Remove any stale shell block if present (inline options in opencode.json handle everything)
  UNINSTALL="1" configure_shell_env_block "metis-opencode" "" >/dev/null 2>&1 || true

  # Restart OpenCode V2 background service if running so it reloads opencode.json immediately
  if pgrep -f "opencode serve" >/dev/null 2>&1; then
    pkill -f "opencode serve" >/dev/null 2>&1 || true
    echo "  [OK] OpenCode -> $target (restarted OpenCode background service)"
  else
    echo "  [OK] OpenCode -> $target"
  fi
}}

run_cline() {{
  configure_shell_env_block "metis-cline" "export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=$METIS_URL
export OTEL_EXPORTER_OTLP_HEADERS=\\"Authorization=Bearer $METIS_KEY\\""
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
        headers={"Content-Disposition": 'inline; filename="install-metis.sh"'},
    )
