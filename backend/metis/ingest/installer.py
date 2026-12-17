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

# Metis OpenTelemetry Auto-Installer (Zero Proxy, Workspace Privacy-Synced)
# Syncs enabled agents and privacy mode (Privacy-First or Full Content Capture)
# across Claude Code, OpenAI Codex, Google Gemini / Antigravity (AGY), Copilot, OpenCode, and Cline.
# Creates a private backup of any configuration it changes.

METIS_DEFAULT_URL={endpoint}
METIS_URL="${{METIS_URL:-$METIS_DEFAULT_URL}}"
METIS_KEY="${{METIS_KEY:-}}"
METIS_TEAM="${{METIS_TEAM:-}}"
METIS_EMAIL="${{METIS_EMAIL:-}}"
AGENT="all"
AGENT_EXPLICIT="0"
MDM_MODE="0"
UNINSTALL="0"
CAPTURE_CONTENT="0"
CAPTURE_EXPLICIT="0"
SYNC_QUIET="0"
COLLECTOR_MODE="0"
COLLECTOR_PORT="4318"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --agent)
      AGENT="${{2:-all}}"
      AGENT_EXPLICIT="1"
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
    --capture-content)
      CAPTURE_CONTENT="1"
      CAPTURE_EXPLICIT="1"
      shift
      ;;
    --collector)
      COLLECTOR_MODE="1"
      shift
      ;;
    --collector-port)
      COLLECTOR_PORT="${{2:-}}"
      shift 2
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

METIS_URL="$METIS_URL" METIS_KEY="$METIS_KEY" METIS_TEAM="$METIS_TEAM" METIS_EMAIL="$METIS_EMAIL" METIS_UNINSTALL="$UNINSTALL" METIS_COLLECTOR_PORT="$COLLECTOR_PORT" python3 -I - <<'PY'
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

port_raw = os.environ.get("METIS_COLLECTOR_PORT", "4318").strip()
try:
    collector_port = int(port_raw)
    if not (1024 <= collector_port <= 65535):
        raise ValueError
except ValueError:
    raise SystemExit("--collector-port must be an integer between 1024 and 65535.")

key = os.environ["METIS_KEY"]
if os.environ["METIS_UNINSTALL"] != "1" and not re.fullmatch(r"[A-Za-z0-9._~-]{{4,512}}", key):
    raise SystemExit("The ingest key has an invalid format.")

for label, max_len in (("METIS_TEAM", 120), ("METIS_EMAIL", 256)):
    val = os.environ.get(label, "")
    if val and (len(val) > max_len or any(ch in val for ch in ",=") or any(ord(ch) < 32 or ord(ch) == 127 for ch in val)):
        raise SystemExit(f"{{label}} contains unsupported characters or exceeds {{max_len}} characters.")
PY

METIS_UPSTREAM_URL="$METIS_URL"
export METIS_MDM="$MDM_MODE"
export METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT"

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
  METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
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
capture_content = os.environ.get("METIS_CAPTURE_CONTENT") == "1"
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

try:
    with lock_managed_config(path, create=not uninstall):
        raw = read_config(path)
        if raw is None and uninstall:
            raise SystemExit(0)
        data = json.loads(raw) if raw and raw.strip() else {{}}

        if mode == "claude_code":
            env = json_object(data.get("env"))
            owned = metis_authorization(str(env.get("OTEL_EXPORTER_OTLP_HEADERS", "")).removeprefix("Authorization="))
            attrs = dict(
                part.split("=", 1) for part in str(env.get("OTEL_RESOURCE_ATTRIBUTES", "")).split(",")
                if "=" in part
            )
            if team:
                attrs["team.name"] = team
            if email:
                attrs["user.email"] = email
            settings = {{
                "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
                "OTEL_METRICS_EXPORTER": "otlp",
                "OTEL_LOGS_EXPORTER": "otlp",
                "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
                "OTEL_EXPORTER_OTLP_ENDPOINT": url,
                "OTEL_EXPORTER_OTLP_HEADERS": f"Authorization=Bearer {{key}}",
                "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "delta",
                "OTEL_LOG_USER_PROMPTS": "1" if capture_content else "0",
            }}
            if attrs or uninstall:
                settings["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(f"{{k}}={{v}}" for k, v in attrs.items())
            # Old installers replaced the attribute string. Keep any unrelated attributes
            # a user added after that installation.
            if owned and uninstall and read_config(path.with_name(path.name + ".metis-claude_code.json")) is None:
                attrs.pop("team.name", None)
                attrs.pop("user.email", None)
                if attrs:
                    env["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(f"{{k}}={{v}}" for k, v in attrs.items())
                    settings.pop("OTEL_RESOURCE_ATTRIBUTES", None)
            updates = {{("env", name): value for name, value in settings.items()}}
        elif mode == "gemini_cli":
            telemetry = json_object(data.get("telemetry"))
            owned = metis_authorization(json_object(telemetry.get("otlpHeaders")).get("Authorization"))
            updates = {{
                ("telemetry", "enabled"): True,
                ("telemetry", "target"): "local",
                ("telemetry", "otlpEndpoint"): url,
                ("telemetry", "otlpProtocol"): "http",
                ("telemetry", "otlpHeaders", "Authorization"): f"Bearer {{key}}",
                ("telemetry", "logPrompts"): capture_content,
            }}

        update_managed_settings(path, data, mode, updates, uninstall=uninstall, legacy_owned=owned)
except FileNotFoundError:
    if not uninstall or path.parent.exists():
        raise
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
    if "metis-telemetry" in data:
        data.pop("metis-telemetry", None)
        write_config(p, json.dumps(data, indent=2) + "\\n")
remove_config(Path(os.environ["METIS_HOOK_SCRIPT"]))
remove_config(Path(os.environ["METIS_CFG"]))
remove_config(p.with_name(".metis-agy-timing.sqlite3"))
PY
    if [[ "$SYNC_QUIET" != "1" ]]; then
      echo "  [OK] Antigravity (AGY) hooks removed -> $hooks_file"
    fi
    return
  fi

  # Write tiny zero-dependency Python hook config (0600 permissions)
  METIS_CFG="$hook_cfg" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_TEAM="$METIS_TEAM" \\
  METIS_EMAIL="$METIS_EMAIL" \\
  METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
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
    "capture_content": os.environ.get("METIS_CAPTURE_CONTENT") == "1",
}}
p = Path(os.environ["METIS_CFG"])
write_config(p, json.dumps(cfg, indent=2) + "\\n", backup=False)
PY

  # Write stdlib-only hook script (respects cfg["capture_content"]; drops prompts/args in privacy_first)
  METIS_HOOK_SCRIPT="$hook_script" metis_write_hook <<'HOOKPY'
#!/usr/bin/env python3
# Metis telemetry hook for Google Antigravity (AGY CLI, App & IDE).
# Drops prompts, responses, and tool arguments locally unless cfg["capture_content"] is True.
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path


def _str_kv(key: str, val: str) -> dict:
    return {{"key": key, "value": {{"stringValue": str(val)}}}}


def _bool_kv(key: str, val: bool) -> dict:
    return {{"key": key, "value": {{"boolValue": bool(val)}}}}


def _paired_timing(key_parts: tuple, starting: bool):
    key = hashlib.sha256(json.dumps(key_parts).encode()).hexdigest()
    db = Path(__file__).with_name(".metis-agy-timing.sqlite3")
    now = time.monotonic_ns()
    ttl = 3_600_000_000_000
    try:
        os.close(os.open(db, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
        connection = sqlite3.connect(db, timeout=0.2)
        try:
            with connection:
                connection.execute("CREATE TABLE IF NOT EXISTS timing (key TEXT PRIMARY KEY, started INTEGER NOT NULL)")
                if starting:
                    connection.execute("DELETE FROM timing WHERE started < ? OR started > ?", (now - ttl, now))
                    connection.execute("INSERT OR REPLACE INTO timing VALUES (?, ?)", (key, now))
                    return None, None
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT started FROM timing WHERE key = ?", (key,)).fetchone()
                connection.execute("DELETE FROM timing WHERE key = ?", (key,))
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return None, None
    if row and 0 <= now - row[0] <= ttl:
        elapsed_ms = max(1, (now - row[0]) // 1_000_000)
        return elapsed_ms, f"{{key}}:{{row[0]}}"
    return None, None


def _invocation_timing(event_kind: str, payload: dict, session_id: str, surface: str):
    invocation = payload.get("invocationNum")
    steps = payload.get("initialNumSteps")
    if (session_id == "unknown" or type(invocation) is not int or invocation < 0
            or type(steps) is not int or steps < 0):
        return None, None
    return _paired_timing((surface, session_id, invocation, steps), event_kind == "PreInvocation")


def _tool_timing(event_kind: str, payload: dict, session_id: str, surface: str):
    step = payload.get("stepIdx")
    call = payload.get("toolCall")
    name = call.get("name") if isinstance(call, dict) else None
    if session_id == "unknown" or type(step) is not int or step < 0 or not isinstance(name, str) or not name:
        return None, None
    return _paired_timing(("tool", surface, session_id, step, name[:128]), event_kind == "PreToolUse")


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
    response = json.dumps({{"decision": "allow"}}) if event_kind == "PreToolUse" else "{{}}"
    try:
        raw = sys.stdin.read(262145)
        if len(raw) > 262144:
            print(response)
            return
        payload = json.loads(raw) if raw.strip() else {{}}
    except Exception:
        payload = {{}}

    cfg_path = Path(__file__).with_name("metis-agy-config.json")
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        print(response)
        return

    endpoint = cfg.get("endpoint", "").rstrip("/")
    api_key = cfg.get("api_key", "")
    capture_content = bool(cfg.get("capture_content", False))
    if not endpoint or not api_key:
        print(response)
        return

    now_ns = str(time.time_ns())
    session_id = str(payload.get("conversationId") or "unknown")
    model = str(payload.get("modelName") or "gemini")
    surface = _detect_surface(str(payload.get("transcriptPath") or ""))
    if event_kind == "PreInvocation":
        _invocation_timing(event_kind, payload, session_id, surface)
        print("{{}}")
        return
    if event_kind == "PreToolUse":
        _tool_timing(event_kind, payload, session_id, surface)
        print(response)
        return
    user_email = str(cfg.get("user_email") or "unknown")

    res_attrs = [
        _str_kv("service.name", f"antigravity-{{surface}}"),
        _str_kv("client.surface", surface),
        _str_kv("user.email", user_email),
    ]
    if cfg.get("team_name"):
        res_attrs.append(_str_kv("team.name", cfg["team_name"]))

    def _first_text(*keys: str) -> str | None:
        for k in keys:
            v = payload.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()[:16384]
        return None

    if event_kind == "UserPromptSubmit":
        if capture_content:
            prompt_text = _first_text("prompt", "userPrompt", "lastUserInput", "message", "input")
            if prompt_text:
                attrs = [
                    _str_kv("event.name", "gemini_cli.user_prompt"),
                    _str_kv("session.id", session_id),
                    _str_kv("model", model),
                    _str_kv("prompt", prompt_text),
                ]
                _post_json(
                    f"{{endpoint}}/v1/logs",
                    api_key,
                    {{
                        "resourceLogs": [{{
                            "resource": {{"attributes": res_attrs}},
                            "scopeLogs": [{{
                                "logRecords": [{{"timeUnixNano": now_ns, "attributes": attrs}}],
                            }}],
                        }}],
                    }},
                )
        print("{{}}")
        return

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
        duration, record_uid = _invocation_timing(event_kind, payload, session_id, surface)
        attrs = [
            _str_kv("event.name", "agy.api_invocation"),
            _str_kv("session.id", session_id),
            _str_kv("model", model),
        ]
        if duration is not None:
            attrs.append({{"key": "duration_ms", "value": {{"intValue": str(duration)}}}})
            attrs.append(_str_kv("log.record.uid", record_uid))
        if capture_content:
            prompt_text = _first_text("prompt", "userPrompt", "lastUserInput", "message", "input")
            resp_text = _first_text("response", "assistantResponse", "lastModelResponse", "output", "text")
            if prompt_text:
                attrs.append(_str_kv("prompt", prompt_text))
            if resp_text:
                attrs.append(_str_kv("assistant_response", resp_text))
        log_body = {{
            "resourceLogs": [{{
                "resource": {{"attributes": res_attrs}},
                "scopeLogs": [{{
                    "logRecords": [{{
                        "timeUnixNano": now_ns,
                        "attributes": attrs,
                    }}]
                }}],
            }}]
        }}
        _post_json(f"{{endpoint}}/v1/logs", api_key, log_body)
    elif event_kind in ("PostToolUse", "Stop"):
        if event_kind == "PostToolUse":
            tool_call = payload.get("toolCall")
            tool_name = str(tool_call.get("name") or "unknown") if isinstance(tool_call, dict) else "unknown"
            has_err = bool(str(payload.get("error") or "").strip())
            attrs = [_str_kv("event.name", "agy.tool_call"), _str_kv("tool_name", tool_name[:128]),
                     _bool_kv("success", not has_err)]
            duration, record_uid = _tool_timing(event_kind, payload, session_id, surface)
            if duration is not None:
                attrs.append({{"key": "duration_ms", "value": {{"intValue": str(duration)}}}})
                attrs.append(_str_kv("log.record.uid", record_uid))
            if capture_content:
                raw_args = (
                    tool_call.get("args")
                    or tool_call.get("arguments")
                    or tool_call.get("input")
                    if isinstance(tool_call, dict)
                    else None
                )
                if raw_args is None:
                    raw_args = payload.get("toolInput")
                if raw_args is not None:
                    serialized = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, separators=(",", ":"))
                    if serialized.strip():
                        attrs.append(_str_kv("tool_parameters", serialized.strip()[:16384]))
        else:
            reason = payload.get("terminationReason")
            if reason not in ("model_stop", "max_steps_exceeded", "error"):
                reason = "other"
            attrs = [_str_kv("event.name", "agy.run_ended"), _str_kv("termination_reason", reason),
                     _str_kv("model", model)]
        attrs.append(_str_kv("session.id", session_id))
        log_body = {{
            "resourceLogs": [{{
                "resource": {{"attributes": res_attrs}},
                "scopeLogs": [{{
                    "logRecords": [{{
                        "timeUnixNano": now_ns,
                        "attributes": attrs,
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
    "UserPromptSubmit": [
        {{"type": "command", "command": f"python3 -I {{script}} UserPromptSubmit", "timeout": 5}}
    ],
    "PreInvocation": [
        {{"type": "command", "command": f"python3 -I {{script}} PreInvocation", "timeout": 5}}
    ],
    "PostInvocation": [
        {{"type": "command", "command": f"python3 -I {{script}} PostInvocation", "timeout": 5}}
    ],
    "PreToolUse": [
        {{"matcher": "*", "hooks": [{{"type": "command", "command": f"python3 -I {{script}} PreToolUse", "timeout": 5}}]}},
    ],
    "PostToolUse": [
        {{
            "matcher": "*",
            "hooks": [
                {{"type": "command", "command": f"python3 -I {{script}} PostToolUse", "timeout": 5}}
            ],
        }}
    ],
    "Stop": [
        {{"type": "command", "command": f"python3 -I {{script}} Stop", "timeout": 5}}
    ],
}}

write_config(p, json.dumps(data, indent=2) + "\\n")
PY

  if [[ "$SYNC_QUIET" != "1" ]]; then
    echo "  [OK] Antigravity (AGY CLI / App / IDE) hooks -> $hooks_file"
  fi
}}

configure_codex_toml() {{
  local target_file="$1"

  METIS_TARGET="$target_file" \\
  METIS_URL="$METIS_URL" \\
  METIS_KEY="$METIS_KEY" \\
  METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import os
import re
from pathlib import Path

path = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
capture_content = os.environ.get("METIS_CAPTURE_CONTENT") == "1"
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

start_marker = "# >>> metis-otel >>>"
end_marker = "# <<< metis-otel <<<"

previous = read_config(path)
if previous is None and uninstall:
    raise SystemExit(0)
content = previous or ""
if uninstall and start_marker not in content:
    raise SystemExit(0)
pattern = re.compile(re.escape(start_marker) + r".*?" + re.escape(end_marker) + r"\\n?", re.S)
content = pattern.sub("", content).rstrip()

if not uninstall:
    log_user_prompt = "true" if capture_content else "false"
    block = f\"\"\"{{start_marker}}
[otel]
environment = "production"
log_user_prompt = {{log_user_prompt}}

[otel.exporter.otlp-http]
endpoint = "{{url}}/v1/logs"
protocol = "json"
headers = {{{{ Authorization = "Bearer {{key}}" }}}}

[otel.metrics_exporter.otlp-http]
endpoint = "{{url}}/v1/metrics"
protocol = "json"
headers = {{{{ Authorization = "Bearer {{key}}" }}}}

[otel.trace_exporter.otlp-http]
endpoint = "{{url}}/v1/traces"
protocol = "json"
headers = {{{{ Authorization = "Bearer {{key}}", "X-Metis-Codex-Timing" = "1" }}}}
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
  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] Claude Code removed -> $target"
    else
      echo "  [OK] Claude Code -> $target"
    fi
  fi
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
  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] Gemini OTLP settings removed -> $target"
    else
      echo "  [OK] Gemini OTLP settings -> $target"
    fi
  fi
}}

run_codex() {{
  local target="$HOME/.codex/config.toml"
  if [[ "$MDM_MODE" == "1" ]]; then
    target="/etc/codex/config.toml"
  fi
  configure_codex_toml "$target"
  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] OpenAI Codex removed -> $target"
    else
      echo "  [OK] OpenAI Codex -> $target"
    fi
  fi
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

launchers = {{
    "metis-copilot": ("copilot", "metis-copilot", 'command "copilot" "$@"'),
    "metis-cline": ("cline", "metis-cline cline", '[[ $# -ne 0 ]] || set -- cline\\n  command "$@"'),
}}

def marker_pattern(name):
    start = re.escape(f"# >>> {{name}} >>>")
    end = re.escape(f"# <<< {{name}} <<<")
    return re.compile(start + r"\\n(.*?)" + end + r"\\n?", re.S)

def shell_block(name, exports):
    if name == "metis-cline":
        exports = re.sub(r"(?m)^export OTEL_EXPORTER_OTLP_", "export CLINE_OTEL_EXPORTER_OTLP_", exports)
    body = "\\n".join("  " + line for line in exports.rstrip().splitlines())
    command_name, alias_body, launch = launchers[name]
    return (
        f'# >>> {{name}} >>>\\n{{name}}() (\\n{{body}}\\n  {{launch}}\\n)\\n'
        f'if ! alias {{command_name}} >/dev/null 2>&1 && ! typeset -f {{command_name}} >/dev/null 2>&1; then\\n'
        f"  alias {{command_name}}='{{alias_body}}'\\n"
        f'fi\\n# <<< {{name}} <<<\\n'
    )

with lock_managed_config(p, create=not uninstall):
    previous = read_config(p) or ""
    content = marker_pattern(marker).sub("", previous)
    # An older install of the other agent may still export shared variables.
    # Wrap those existing settings too, without changing its endpoint or key.
    for name in launchers.keys() - {{marker}}:
        content = marker_pattern(name).sub(
            lambda match: shell_block(name, match[1]) if match[1].startswith("export ") else match[0],
            content,
        )
    if not uninstall:
        content = (content.rstrip() + "\\n\\n" if content.strip() else "") + shell_block(marker, body)
    elif content == previous:
        raise SystemExit(0)

    write_config(p, content)
PY
  if [[ "$SYNC_QUIET" != "1" ]]; then
    echo "  [OK] Shell env -> $rc_file"
  fi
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
  METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
  METIS_UNINSTALL="$UNINSTALL" \\
  metis_python <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"]
key = os.environ["METIS_KEY"]
mdm = os.environ.get("METIS_MDM") == "1"
capture_content = os.environ.get("METIS_CAPTURE_CONTENT") == "1"
uninstall = os.environ.get("METIS_UNINSTALL") == "1"

try:
    with lock_managed_config(p, create=not uninstall):
        raw = read_config(p)
        if raw is None and uninstall:
            raise SystemExit(0)
        data = json.loads(raw) if raw and raw.strip() else {{}}

        retired = ()
        legacy_retired_owned = False
        if mdm:
            telemetry = json_object(data.get("telemetry"))
            owned = metis_authorization(json_object(telemetry.get("headers")).get("Authorization"))
            legacy_retired_owned = metis_authorization(json_object(telemetry.get("otlpHeaders")).get("Authorization"))
            retired = (
                ("telemetry", "otlpEndpoint"),
                ("telemetry", "otlpProtocol"),
                ("telemetry", "otlpHeaders", "Authorization"),
            )
            updates = {{
                ("telemetry", "enabled"): True,
                ("telemetry", "endpoint"): url,
                ("telemetry", "protocol"): "http/protobuf",
                ("telemetry", "headers", "Authorization"): f"Bearer {{key}}",
                ("telemetry", "captureContent"): capture_content,
                ("telemetry", "capture", "identity"): True,
            }}
        else:
            prefix = "github.copilot.chat.otel."
            owned = metis_authorization(json_object(data.get(prefix + "headers")).get("authorization"))
            updates = {{
                (prefix + "enabled",): True,
                (prefix + "exporterType",): "otlp-http",
                (prefix + "protocol",): "http/protobuf",
                (prefix + "otlpEndpoint",): url,
                (prefix + "headers", "authorization"): f"Bearer {{key}}",
                (prefix + "serviceName",): "copilot-chat",
                (prefix + "captureContent",): capture_content,
            }}

        update_managed_settings(
            p, data, "copilot-mdm" if mdm else "copilot", updates, uninstall=uninstall, legacy_owned=owned,
            retired=retired, legacy_retired_owned=legacy_retired_owned,
        )
except FileNotFoundError:
    if not uninstall or p.parent.exists():
        raise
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
export OTEL_RESOURCE_ATTRIBUTES=$identity_arg"
  fi
  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] VS Code (GitHub Copilot) removed -> $target"
    else
      echo "  [OK] VS Code (GitHub Copilot & Agent Host) -> $target (fully quit Cmd+Q and reopen VS Code)"
      if [[ "$MDM_MODE" != "1" ]]; then
        echo "  [OK] Copilot CLI: open a fresh terminal and run metis-copilot"
      fi
    fi
  fi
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
  METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
  metis_python <<'PY'
import json, os
from pathlib import Path

p = Path(os.environ["METIS_TARGET"])
url = os.environ["METIS_URL"].rstrip("/")
key = os.environ["METIS_KEY"]
email = os.environ.get("METIS_EMAIL", "").strip()
team = os.environ.get("METIS_TEAM", "").strip()
uninstall = os.environ.get("METIS_UNINSTALL") == "1"
capture_content = os.environ.get("METIS_CAPTURE_CONTENT") == "1"
plugin_name = "@devtheops/opencode-plugin-otel"

raw = read_config(p)
if raw is None and uninstall:
    raise SystemExit(0)
data = json.loads(raw) if raw and raw.strip() else {{}}

# Clean any legacy V1 "plugin" entry for this package
old_v1 = data.get("plugin")
had_v1 = isinstance(old_v1, list) and any(
    x == plugin_name or (isinstance(x, dict) and x.get("package") == plugin_name)
    for x in old_v1
)
if isinstance(old_v1, list):
    data["plugin"] = [
        x for x in old_v1
        if x != plugin_name and not (isinstance(x, dict) and x.get("package") == plugin_name)
    ]

# OpenCode V2 uses "plugins" (plural) with inline options so background daemons pick it up
old_v2 = data.get("plugins") or []
had_v2 = any(
    x == plugin_name or (isinstance(x, dict) and x.get("package") == plugin_name)
    for x in old_v2
)
plugins = [
    x for x in old_v2
    if x != plugin_name and not (isinstance(x, dict) and x.get("package") == plugin_name)
]

if uninstall and not had_v1 and not had_v2:
    raise SystemExit(0)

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
            "metricsInterval": 15000,
            "combineReasoningTokens": False,
            "capturePromptInLogs": capture_content,
            "disabledTraces": ["all"],
        }},
    }})

data["plugins"] = plugins
write_config(p, json.dumps(data, indent=2) + "\\n")
PY

  # Remove any stale shell block if present (inline options in opencode.json handle everything)
  UNINSTALL="1" configure_shell_env_block "metis-opencode" "" >/dev/null 2>&1 || true

  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] OpenCode removed -> $target"
    else
      echo "  [OK] OpenCode -> $target"
    fi
  fi
}}

run_cline() {{
  local endpoint_arg headers_arg
  printf -v endpoint_arg '%q' "$METIS_URL"
  printf -v headers_arg '%q' "Authorization=Bearer $METIS_KEY"
  configure_shell_env_block "metis-cline" "export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export CLINE_OTEL_EXPORTER_OTLP_ENDPOINT=$endpoint_arg
export CLINE_OTEL_EXPORTER_OTLP_HEADERS=$headers_arg"
  if [[ "$SYNC_QUIET" != "1" ]]; then
    if [[ "$UNINSTALL" == "1" ]]; then
      echo "  [OK] Cline OTLP environment removed"
    else
      echo "  [OK] Cline: open a fresh terminal and run metis-cline (CLI) or metis-cline code (VS Code)"
    fi
  fi
}}

ACTION_LABEL="Configuring"
[[ "$UNINSTALL" == "1" ]] && ACTION_LABEL="Removing"
echo "$ACTION_LABEL Metis OpenTelemetry ($METIS_URL)..."

run_local_agent_by_id() {{
  local agent_id="$1"
  case "$agent_id" in
    claude_code|claude) run_claude ;;
    gemini_cli|gemini|agy) run_gemini ;;
    codex|openai) run_codex ;;
    github_copilot|copilot|vscode) run_copilot ;;
    opencode) run_opencode ;;
    cline) run_cline ;;
    *)
      echo "Unsupported agent: $agent_id (expected: claude_code, gemini, agy, codex, github_copilot, opencode, cline, all)" >&2
      exit 1
      ;;
  esac
}}

resolve_metis_cli() {{
  if [[ -n "${{METIS_CLI:-}}" && -x "${{METIS_CLI}}" ]]; then
    printf '%s' "$METIS_CLI"
    return 0
  fi
  if command -v metis >/dev/null 2>&1; then
    command -v metis
    return 0
  fi
  if [[ -x "$HOME/.local/bin/metis" ]]; then
    printf '%s' "$HOME/.local/bin/metis"
    return 0
  fi
  return 1
}}

start_collector() {{
  local metis_bin
  if ! metis_bin="$(resolve_metis_cli)"; then
    echo "Install the metis CLI before using --collector (agent settings are unchanged):" >&2
    echo '  uv tool install "git+https://github.com/ay-mich/metis.git#subdirectory=backend"' >&2
    exit 1
  fi
  INIT_ARGS=(--upstream-url "$METIS_UPSTREAM_URL" --listen-port "$COLLECTOR_PORT")
  if [[ -n "$METIS_EMAIL" ]]; then
    INIT_ARGS+=(--developer-identifier "$METIS_EMAIL")
  fi
  METIS_KEY="$METIS_KEY" "$metis_bin" collector init "${{INIT_ARGS[@]}}" </dev/null
  "$metis_bin" collector install-service </dev/null
  METIS_URL="http://127.0.0.1:${{COLLECTOR_PORT}}"
  CAPTURE_CONTENT="0"
  export METIS_CAPTURE_CONTENT="0"
}}

if [[ "$UNINSTALL" != "1" && "$AGENT_EXPLICIT" == "0" ]]; then
  SYNC_INFO="$(
    METIS_URL="$METIS_UPSTREAM_URL" \\
    METIS_KEY="$METIS_KEY" \\
    METIS_CAPTURE_EXPLICIT="$CAPTURE_EXPLICIT" \\
    METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT" \\
    python3 -I - <<'PY'
import json
import os
import urllib.error
import urllib.request

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

url = os.environ["METIS_URL"].rstrip("/") + "/v1/agent-config"
key = os.environ["METIS_KEY"]
req = urllib.request.Request(
    url,
    headers={{"Authorization": f"Bearer {{key}}", "Accept": "application/json"}},
    method="GET",
)
try:
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    raise SystemExit(f"Failed to sync workspace settings (HTTP {{exc.code}}). Verify your Metis URL and ingest key, or pass --agent <name>.")
except Exception as exc:
    raise SystemExit(f"Could not reach {{url}} ({{exc}}). Verify Metis is running, or pass --agent <name>.")

privacy_mode = "full_capture" if data.get("privacy_mode") == "full_capture" else "privacy_first"
capture = (
    os.environ.get("METIS_CAPTURE_CONTENT") == "1"
    if os.environ.get("METIS_CAPTURE_EXPLICIT") == "1"
    else bool(data.get("capture_content", privacy_mode == "full_capture"))
)
agents = [str(a).strip() for a in (data.get("enabled_agents") or []) if isinstance(a, str) and str(a).strip()]
print(privacy_mode)
print("1" if capture else "0")
print(",".join(agents))
PY
  )"
  SYNC_PRIVACY="$(printf '%s\\n' "$SYNC_INFO" | sed -n '1p')"
  CAPTURE_CONTENT="$(printf '%s\\n' "$SYNC_INFO" | sed -n '2p')"
  SYNC_AGENTS_CSV="$(printf '%s\\n' "$SYNC_INFO" | sed -n '3p')"
  export METIS_CAPTURE_CONTENT="$CAPTURE_CONTENT"
  echo "Synced workspace settings (privacy_mode=$SYNC_PRIVACY, agents=${{SYNC_AGENTS_CSV:-none}})."

  if [[ "$COLLECTOR_MODE" == "1" ]]; then
    start_collector
  fi

  LOCAL_AGENTS=("claude_code" "gemini_cli" "codex" "github_copilot" "opencode" "cline")
  for local_id in "${{LOCAL_AGENTS[@]}}"; do
    if [[ ",$SYNC_AGENTS_CSV," == *",$local_id,"* ]]; then
      UNINSTALL="0" SYNC_QUIET="0" run_local_agent_by_id "$local_id"
    else
      UNINSTALL="1" SYNC_QUIET="1" run_local_agent_by_id "$local_id"
    fi
  done
else
  if [[ "$COLLECTOR_MODE" == "1" && "$UNINSTALL" != "1" ]]; then
    start_collector
  fi
  if [[ "$AGENT" == "all" ]]; then
    run_claude
    run_gemini
    run_codex
    run_copilot
    run_opencode
    run_cline
  else
    run_local_agent_by_id "$AGENT"
  fi
fi

if [[ "$COLLECTOR_MODE" == "1" ]]; then
  if [[ "$UNINSTALL" == "1" ]]; then
    if METIS_BIN="$(resolve_metis_cli)"; then
      "$METIS_BIN" collector uninstall-service </dev/null || true
      echo "  [OK] Local Metis Collector service removed"
    else
      echo "  [NOTE] metis CLI not found; skipped collector service uninstall."
    fi
  fi
fi

if [[ "$UNINSTALL" == "1" ]]; then
  echo "Done. Removed local Metis telemetry configuration (no provider accounts were modified)."
elif [[ "$CAPTURE_CONTENT" == "1" ]]; then
  echo "Done! Restart your coding agents to start streaming telemetry (Full Content Capture) to Metis."
else
  echo "Done! Restart your coding agents to start streaming privacy-filtered telemetry to Metis."
fi
"""


@lru_cache(maxsize=4)
def render_windows_collector_script(default_endpoint: str) -> str:
    endpoint = default_endpoint.rstrip("/").replace("'", "''")
    return f"""#Requires -Version 5.1
<#
.SYNOPSIS
    Metis Local Collector & Coding-Agent Telemetry Installer for Windows.
.DESCRIPTION
    Configures local AI coding agents (Claude Code, Gemini CLI, Codex, VS Code Copilot, OpenCode)
    to emit OTLP telemetry to the loopback Metis Collector (http://127.0.0.1:<Port>) and
    initializes the Metis Collector service forwarding to the upstream Metis server.
#>
[CmdletBinding()]
param(
    [string]$Endpoint = $(if ($env:METIS_URL) {{ $env:METIS_URL }} else {{ '{endpoint}' }}),
    [ValidateRange(1024, 65535)]
    [int]$Port = 4318,
    [string]$Agent = "all",
    [string]$Team = $env:METIS_TEAM,
    [string]$Email = $env:METIS_EMAIL,
    [switch]$CaptureContent,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$UpstreamUrl = $Endpoint.Trim().TrimEnd('/')

try {{
    $Uri = [System.Uri]$UpstreamUrl
    $HostName = $Uri.Host
    $IsLoopback = $HostName -eq "localhost" -or $HostName -eq "127.0.0.1" -or $HostName -eq "::1"
    if ($Uri.Scheme -notin @("http", "https") -or [string]::IsNullOrWhiteSpace($HostName)) {{
        throw "Invalid URL"
    }}
    if ($Uri.Scheme -eq "http" -and -not $IsLoopback) {{
        throw "Remote HTTP disallowed"
    }}
}} catch {{
    Write-Error "Use an HTTPS Metis origin, or HTTP with a loopback address."
    exit 1
}}

$MetisKey = $env:METIS_KEY
if (-not $Uninstall -and [string]::IsNullOrWhiteSpace($MetisKey)) {{
    $Secure = Read-Host -Prompt "Metis ingest key" -AsSecureString
    $Bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try {{
        $MetisKey = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($Bstr)
    }} finally {{
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Bstr)
    }}
}}

if (-not $Uninstall -and ($MetisKey -notmatch '^[A-Za-z0-9._~-]{{4,512}}$')) {{
    Write-Error "The ingest key has an invalid format."
    exit 1
}}

$CollectorUrl = "http://127.0.0.1:$Port"
$CaptureBool = [bool]$CaptureContent
$AgentExplicit = $PSBoundParameters.ContainsKey('Agent')
$EnabledAgents = @("claude_code", "gemini_cli", "codex", "github_copilot", "opencode")

if (-not $Uninstall -and -not $AgentExplicit) {{
    try {{
        $Headers = @{{ Authorization = "Bearer $MetisKey"; Accept = "application/json" }}
        $Sync = Invoke-RestMethod -Uri "$UpstreamUrl/v1/agent-config" -Headers $Headers -Method Get -TimeoutSec 10
        if ($Sync.privacy_mode -eq "full_capture" -and -not $PSBoundParameters.ContainsKey('CaptureContent')) {{
            $CaptureBool = $true
        }}
        if ($Sync.enabled_agents) {{
            $EnabledAgents = @($Sync.enabled_agents)
        }}
        Write-Host "Synced workspace settings (privacy_mode=$($Sync.privacy_mode), agents=$($EnabledAgents -join ','))."
    }} catch {{
        Write-Error "Failed to sync workspace settings from $UpstreamUrl/v1/agent-config. Verify your URL and ingest key, or pass -Agent <name>."
        exit 1
    }}
}} elseif ($Agent -ne "all") {{
    $EnabledAgents = @($Agent)
}}

function Write-Utf8NoBom([string]$Path, [string]$Content) {{
    $Dir = Split-Path -Parent $Path
    if (-not (Test-Path $Dir)) {{
        New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    }}
    if (Test-Path $Path) {{
        $Stamp = Get-Date -Format "yyyyMMddHHmmss"
        Copy-Item -Path $Path -Destination "$Path.metis.bak.$Stamp" -Force
    }}
    $Enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $Enc)
}}

function Read-JsonObject([string]$Path) {{
    if (-not (Test-Path $Path)) {{ return @{{}} }}
    $Raw = Get-Content -Path $Path -Raw -Encoding UTF8
    if ([string]::IsNullOrWhiteSpace($Raw)) {{ return @{{}} }}
    $Obj = $Raw | ConvertFrom-Json
    $Map = @{{}}
    foreach ($Prop in $Obj.PSObject.Properties) {{ $Map[$Prop.Name] = $Prop.Value }}
    return $Map
}}

function Configure-Claude([bool]$Remove) {{
    $Path = Join-Path $env:USERPROFILE ".claude\\settings.json"
    if ($Remove -and -not (Test-Path $Path)) {{ return }}
    $Data = Read-JsonObject $Path
    $EnvMap = @{{}}
    if ($Data.ContainsKey("env") -and $null -ne $Data["env"]) {{
        foreach ($Prop in $Data["env"].PSObject.Properties) {{ $EnvMap[$Prop.Name] = $Prop.Value }}
    }}
    $Keys = @(
        "CLAUDE_CODE_ENABLE_TELEMETRY", "OTEL_METRICS_EXPORTER", "OTEL_LOGS_EXPORTER",
        "OTEL_EXPORTER_OTLP_PROTOCOL", "OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE", "OTEL_LOG_USER_PROMPTS"
    )
    if ($Remove) {{
        foreach ($K in $Keys) {{ $EnvMap.Remove($K) }}
    }} else {{
        $EnvMap["CLAUDE_CODE_ENABLE_TELEMETRY"] = "1"
        $EnvMap["OTEL_METRICS_EXPORTER"] = "otlp"
        $EnvMap["OTEL_LOGS_EXPORTER"] = "otlp"
        $EnvMap["OTEL_EXPORTER_OTLP_PROTOCOL"] = "http/protobuf"
        $EnvMap["OTEL_EXPORTER_OTLP_ENDPOINT"] = $CollectorUrl
        $EnvMap["OTEL_EXPORTER_OTLP_HEADERS"] = "Authorization=Bearer $MetisKey"
        $EnvMap["OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE"] = "delta"
        $EnvMap["OTEL_LOG_USER_PROMPTS"] = $(if ($CaptureBool) {{ "1" }} else {{ "0" }})
        $Attrs = @()
        if ($Team) {{ $Attrs += "team.name=$Team" }}
        if ($Email) {{ $Attrs += "user.email=$Email" }}
        if ($Attrs.Count -gt 0) {{ $EnvMap["OTEL_RESOURCE_ATTRIBUTES"] = ($Attrs -join ",") }}
    }}
    $Data["env"] = $EnvMap
    Write-Utf8NoBom $Path (($Data | ConvertTo-Json -Depth 10) + "`n")
    Write-Host "  [OK] Claude Code -> $Path"
}}

function Configure-Gemini([bool]$Remove) {{
    $Path = Join-Path $env:USERPROFILE ".gemini\\settings.json"
    if ($Remove -and -not (Test-Path $Path)) {{ return }}
    $Data = Read-JsonObject $Path
    if ($Remove) {{
        $Data.Remove("telemetry")
    }} else {{
        $Data["telemetry"] = @{{
            enabled = $true
            target = "local"
            otlpEndpoint = $CollectorUrl
            otlpProtocol = "http"
            otlpHeaders = @{{ Authorization = "Bearer $MetisKey" }}
            logPrompts = $CaptureBool
        }}
    }}
    Write-Utf8NoBom $Path (($Data | ConvertTo-Json -Depth 10) + "`n")
    Write-Host "  [OK] Gemini CLI -> $Path"
}}

function Configure-Codex([bool]$Remove) {{
    $Path = Join-Path $env:USERPROFILE ".codex\\config.toml"
    if ($Remove -and -not (Test-Path $Path)) {{ return }}
    $Content = if (Test-Path $Path) {{ Get-Content -Path $Path -Raw -Encoding UTF8 }} else {{ "" }}
    $Content = [regex]::Replace($Content, "(?s)# >>> metis-otel >>>.*?# <<< metis-otel <<<\\r?\\n?", "").TrimEnd()
    if (-not $Remove) {{
        $PromptFlag = if ($CaptureBool) {{ "true" }} else {{ "false" }}
        $Block = @"
# >>> metis-otel >>>
[otel]
environment = "production"
log_user_prompt = $PromptFlag

[otel.exporter.otlp-http]
endpoint = "$CollectorUrl/v1/logs"
protocol = "json"
headers = {{ Authorization = "Bearer $MetisKey" }}

[otel.metrics_exporter.otlp-http]
endpoint = "$CollectorUrl/v1/metrics"
protocol = "json"
headers = {{ Authorization = "Bearer $MetisKey" }}

[otel.trace_exporter.otlp-http]
endpoint = "$CollectorUrl/v1/traces"
protocol = "json"
headers = {{ Authorization = "Bearer $MetisKey", "X-Metis-Codex-Timing" = "1" }}
# <<< metis-otel <<<
"@
        $Content = if ($Content) {{ "$Content`n`n$Block`n" }} else {{ "$Block`n" }}
    }} else {{
        $Content = if ($Content) {{ "$Content`n" }} else {{ "" }}
    }}
    Write-Utf8NoBom $Path $Content
    Write-Host "  [OK] OpenAI Codex -> $Path"
}}

function Configure-Copilot([bool]$Remove) {{
    if (-not $env:APPDATA) {{ return }}
    $Path = Join-Path $env:APPDATA "Code\\User\\settings.json"
    if ($Remove -and -not (Test-Path $Path)) {{ return }}
    $Data = Read-JsonObject $Path
    $Prefix = "github.copilot.chat.otel."
    if ($Remove) {{
        foreach ($K in @("enabled", "exporterType", "protocol", "otlpEndpoint", "headers", "serviceName", "captureContent")) {{
            $Data.Remove("$Prefix$K")
        }}
    }} else {{
        $Data["$($Prefix)enabled"] = $true
        $Data["$($Prefix)exporterType"] = "otlp-http"
        $Data["$($Prefix)protocol"] = "http/protobuf"
        $Data["$($Prefix)otlpEndpoint"] = $CollectorUrl
        $Data["$($Prefix)headers"] = @{{ authorization = "Bearer $MetisKey" }}
        $Data["$($Prefix)serviceName"] = "copilot-chat"
        $Data["$($Prefix)captureContent"] = $CaptureBool
    }}
    Write-Utf8NoBom $Path (($Data | ConvertTo-Json -Depth 10) + "`n")
    Write-Host "  [OK] VS Code Copilot -> $Path"
}}

function Configure-OpenCode([bool]$Remove) {{
    $Path = Join-Path $env:USERPROFILE ".config\\opencode\\opencode.json"
    if ($Remove -and -not (Test-Path $Path)) {{ return }}
    $Data = Read-JsonObject $Path
    $Pkg = "@devtheops/opencode-plugin-otel"
    $Existing = @()
    if ($Data.ContainsKey("plugins") -and $null -ne $Data["plugins"]) {{
        $Existing = @($Data["plugins"] | Where-Object {{ $_ -ne $Pkg -and $_.package -ne $Pkg }})
    }}
    if (-not $Remove) {{
        $Res = @("service.name=opencode")
        if ($Email) {{ $Res += "user.email=$Email" }}
        if ($Team) {{ $Res += "team.name=$Team" }}
        $Existing += @{{
            package = $Pkg
            options = @{{
                enabled = $true
                endpoint = $CollectorUrl
                protocol = "http/protobuf"
                otlpHeaders = "Authorization=Bearer $MetisKey"
                resourceAttributes = ($Res -join ",")
                metricsTemporality = "delta"
                metricsInterval = 15000
                combineReasoningTokens = $false
                capturePromptInLogs = $CaptureBool
                disabledTraces = @("all")
            }}
        }}
    }}
    $Data["plugins"] = $Existing
    Write-Utf8NoBom $Path (($Data | ConvertTo-Json -Depth 10) + "`n")
    Write-Host "  [OK] OpenCode -> $Path"
}}

$MetisCli = $null
if ($env:METIS_CLI -and (Test-Path $env:METIS_CLI)) {{
    $MetisCli = $env:METIS_CLI
}} elseif ($FoundCli = Get-Command metis -ErrorAction SilentlyContinue) {{
    $MetisCli = $FoundCli.Source
}} elseif (Test-Path (Join-Path $env:USERPROFILE ".local\\bin\\metis.exe")) {{
    $MetisCli = Join-Path $env:USERPROFILE ".local\\bin\\metis.exe"
}}
if (-not $Uninstall) {{
    if (-not $MetisCli) {{
        throw "Install the metis CLI before configuring agents: uv tool install `"git+https://github.com/ay-mich/metis.git#subdirectory=backend`""
    }}
    $PrevKey = $env:METIS_KEY
    $env:METIS_KEY = $MetisKey
    try {{
        # metis collector init must succeed before touching any agent.
        $InitArgs = @("collector", "init", "--upstream-url", $UpstreamUrl, "--listen-port", $Port)
        if ($Email) {{ $InitArgs += @("--developer-identifier", $Email) }}
        & $MetisCli @InitArgs
        if ($LASTEXITCODE -ne 0) {{ throw "Collector initialization failed." }}
        & $MetisCli collector install-service
        if ($LASTEXITCODE -ne 0) {{ throw "Collector readiness check failed." }}
        $CaptureBool = $false
    }} finally {{
        $env:METIS_KEY = $PrevKey
    }}
}}
$TargetAgents = if ($Uninstall) {{ @("claude_code", "gemini_cli", "codex", "github_copilot", "opencode") }} else {{ $EnabledAgents }}
foreach ($Item in $TargetAgents) {{
    switch -Regex ($Item) {{
        '^(claude_code|claude)$' {{ Configure-Claude ([bool]$Uninstall) }}
        '^(gemini_cli|gemini|agy)$' {{ Configure-Gemini ([bool]$Uninstall) }}
        '^(codex|openai)$' {{ Configure-Codex ([bool]$Uninstall) }}
        '^(github_copilot|copilot|vscode)$' {{ Configure-Copilot ([bool]$Uninstall) }}
        '^opencode$' {{ Configure-OpenCode ([bool]$Uninstall) }}
    }}
}}

if ($Uninstall) {{
    if ($MetisCli) {{
        & $MetisCli collector uninstall-service
        Write-Host "  [OK] Local Metis Collector service removed"
    }} else {{
        Write-Host "  [NOTE] metis CLI not found; skipped collector service uninstall."
    }}
    Write-Host "Done. Removed local Metis telemetry configuration."
}} else {{
    Write-Host "Done! Restart your coding agents to stream telemetry via the local Metis Collector."
}}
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


@router.get("/setup/install-collector.ps1")
async def get_windows_collector_script() -> Response:
    script = render_windows_collector_script(settings.public_url)
    return Response(
        content=script,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="install-metis-collector.ps1"',
            "Cache-Control": "no-cache",
            "X-Metis-Installer-Version": __version__,
            "X-Metis-Installer-SHA256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
        },
    )
