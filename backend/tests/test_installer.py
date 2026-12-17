from __future__ import annotations

import ast
import grp
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from starlette.requests import Request

from metis import __version__
from metis.auth import ResolvedKey
from metis.ingest import install_files
from metis.ingest.install_files import update_managed_settings
from metis.ingest.installer import (
    get_install_script,
    get_windows_collector_script,
    render_install_script,
    render_windows_collector_script,
)
from metis.ingest.router import get_agent_config


def _run_installer(home: Path, *args: str, key: str = "synthetic_test_key"):
    return subprocess.run(
        ["bash", "-s", "--", *args],
        input=render_install_script("http://localhost:8000"),
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "HOME": str(home),
            "METIS_KEY": key,
            "METIS_URL": "http://localhost:8000",
        },
        check=False,
    )


def test_install_script_embedded_python_blocks_are_syntactically_valid() -> None:
    """Every embedded Python heredoc in install.sh must parse cleanly with ast.parse."""
    script = render_install_script("http://localhost:8000")
    heredocs = re.findall(r"<<'(PY|HOOKPY)'\n(.*?)\n\1\b", script, flags=re.DOTALL)
    assert len(heredocs) >= 5, "Expected embedded Python heredocs in install.sh"
    for idx, (_tag, body) in enumerate(heredocs):
        try:
            ast.parse(body)
        except SyntaxError as exc:
            raise AssertionError(
                f"Embedded Python heredoc #{idx} in install.sh has a SyntaxError: {exc}"
            ) from exc


def test_install_script_codex_writes_valid_toml_config(tmp_path: Path) -> None:
    """Regression test: --agent codex must write valid TOML headers without f-string errors."""
    script = render_install_script("http://localhost:8000")
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "METIS_KEY": "mt_live_test_codex_key",
    }
    proc = subprocess.run(
        ["bash", "-s", "--", "--agent", "codex"],
        input=script,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"install.sh --agent codex failed:\n{proc.stderr}"

    codex_cfg = tmp_path / ".codex" / "config.toml"
    assert codex_cfg.exists()
    content = codex_cfg.read_text(encoding="utf-8")
    assert 'endpoint = "http://localhost:8000/v1/logs"' in content
    assert 'endpoint = "http://localhost:8000/v1/metrics"' in content
    assert 'endpoint = "http://localhost:8000/v1/traces"' in content
    assert 'headers = { Authorization = "Bearer mt_live_test_codex_key" }' in content
    assert '"X-Metis-Codex-Timing" = "1"' in content


def test_antigravity_invocation_hooks_emit_timing_without_content(tmp_path, monkeypatch) -> None:
    proc = _run_installer(tmp_path, "--agent", "agy")
    assert proc.returncode == 0, proc.stderr
    config = tmp_path / ".gemini" / "config"
    hooks = json.loads((config / "hooks.json").read_text())
    assert hooks["metis-telemetry"]["PreInvocation"][0]["command"].endswith(" PreInvocation")
    hook = config / "metis-agy-hook.py"
    entry = runpy.run_path(str(hook))["main"]
    messages = []
    monkeypatch.setitem(entry.__globals__, "_post_json", lambda _, __, body: messages.append(body))
    ticks = iter((1_000_000_000, 3_000_000_000, 4_000_000_000))
    monkeypatch.setitem(entry.__globals__, "time", SimpleNamespace(monotonic_ns=lambda: next(ticks), time_ns=lambda: 0))
    payload = {
        "invocationNum": 0, "initialNumSteps": 10, "conversationId": "test",
        "modelName": "test-model", "lastUserInput": "private-content-do-not-send",
    }
    for event in ("PreInvocation", "PostInvocation", "PostInvocation"):
        monkeypatch.setattr(sys, "argv", [str(hook), event])
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        entry()
    first, unmatched = [body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] for body in messages]
    assert {"key": "duration_ms", "value": {"intValue": "2000"}} in first
    assert any(item["key"] == "log.record.uid" for item in first)
    assert all(item["key"] != "duration_ms" for item in unmatched)
    assert "private-content-do-not-send" not in str(messages)
    timing = config / ".metis-agy-timing.sqlite3"
    assert stat.S_IMODE(timing.stat().st_mode) == 0o600
    assert "private-content-do-not-send" not in repr(timing.read_bytes())


def test_opencode_setup_exports_reasoning_separately(tmp_path: Path) -> None:
    proc = _run_installer(tmp_path, "--agent", "opencode")
    assert proc.returncode == 0, proc.stderr
    config = json.loads((tmp_path / ".config/opencode/opencode.json").read_text())
    options = config["plugins"][0]["options"]
    assert options["combineReasoningTokens"] is False
    assert options["metricsTemporality"] == "delta"
    assert options["metricsInterval"] == 15000


def test_antigravity_tool_timing_and_stop_only_send_metadata(tmp_path, monkeypatch, capsys) -> None:
    proc = _run_installer(tmp_path, "--agent", "agy")
    assert proc.returncode == 0, proc.stderr
    config = tmp_path / ".gemini" / "config"
    hooks = json.loads((config / "hooks.json").read_text())["metis-telemetry"]
    assert set(hooks) >= {"PreToolUse", "PostToolUse", "Stop"}
    hook = config / "metis-agy-hook.py"
    entry = runpy.run_path(str(hook))["main"]
    sent = []
    monkeypatch.setitem(entry.__globals__, "_post_json", lambda _, __, body: sent.append(body))
    times = iter((1_000_000_000, 2_500_000_000))
    monkeypatch.setitem(entry.__globals__, "time", SimpleNamespace(monotonic_ns=lambda: next(times), time_ns=lambda: 23))
    payload = {"conversationId": "sample", "stepIdx": 7, "toolCall": {"name": "read_file", "args": {"path": "private-data"}},
               "terminationReason": "max_steps_exceeded", "lastUserInput": "private-data"}
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        monkeypatch.setattr(sys, "argv", [str(hook), event])
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        entry()
    assert json.loads(capsys.readouterr().out.splitlines()[0]) == {"decision": "allow"}
    assert "private-data" not in repr(sent)
    attrs = [body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] for body in sent]
    assert {"key": "duration_ms", "value": {"intValue": "1500"}} in attrs[0]
    assert {"key": "termination_reason", "value": {"stringValue": "max_steps_exceeded"}} in attrs[1]


def test_installer_rotation_and_uninstall_keep_configs_and_backups_private(tmp_path: Path) -> None:
    config_dir = tmp_path / ".codex"
    config_dir.mkdir()
    config = config_dir / "config.toml"
    config.write_text('profile = "example"\n')
    assert _run_installer(tmp_path, "--agent", "codex", key="test_first").returncode == 0
    assert _run_installer(tmp_path, "--agent", "codex", key="test_second").returncode == 0
    contents = tomllib.loads(config.read_text())
    assert contents["profile"] == "example"
    assert contents["otel"]["exporter"]["otlp-http"]["headers"]["Authorization"] == "Bearer test_second"
    assert _run_installer(tmp_path, "--agent", "codex", "--uninstall", key="").returncode == 0
    assert tomllib.loads(config.read_text()) == {"profile": "example"}
    backups = list(config_dir.glob("config.toml.metis.bak.*"))
    assert len(backups) == 3
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in [config, *backups])


@pytest.mark.parametrize("link_parent", [True, False])
def test_installer_does_not_follow_config_symlinks(tmp_path: Path, link_parent: bool) -> None:
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "config.toml"
    target.write_text('profile = "keep"\n')
    config_dir = home / ".codex"
    if link_parent:
        config_dir.symlink_to(outside, target_is_directory=True)
    else:
        config_dir.mkdir()
        (config_dir / "config.toml").symlink_to(target)
    assert _run_installer(home, "--agent", "codex").returncode != 0
    assert target.read_text() == 'profile = "keep"\n'
    assert not list(outside.glob("*.metis.bak.*"))


def test_installer_rejects_remote_http_and_cli_keys_before_writing(tmp_path: Path) -> None:
    invalid = _run_installer(tmp_path, "--endpoint", "http://example.test", "--agent", "codex")
    assert invalid.returncode != 0
    assert "HTTPS" in invalid.stderr
    cli_key = _run_installer(tmp_path, "--key", "synthetic_cli_value", "--agent", "codex")
    assert cli_key.returncode != 0
    assert "synthetic_cli_value" not in cli_key.stderr
    assert not (tmp_path / ".codex").exists()


async def test_installer_response_identifies_exact_download() -> None:
    response = await get_install_script()
    assert response.headers["X-Metis-Installer-Version"] == __version__
    assert response.headers["X-Metis-Installer-SHA256"] == hashlib.sha256(response.body).hexdigest()
    assert response.headers["Content-Disposition"] == 'attachment; filename="install-metis.sh"'
    assert b"curl -fsSL" not in response.body


def test_installer_capture_content_flag_toggles_client_prompt_logging(tmp_path: Path) -> None:
    # Default (Privacy-First): prompt logging disabled
    assert _run_installer(tmp_path, "--agent", "claude").returncode == 0
    claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert claude_cfg["env"]["OTEL_LOG_USER_PROMPTS"] == "0"

    assert _run_installer(tmp_path, "--agent", "gemini").returncode == 0
    gemini_cfg = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    assert gemini_cfg["telemetry"]["logPrompts"] is False

    assert _run_installer(tmp_path, "--agent", "codex").returncode == 0
    assert "log_user_prompt = false" in (tmp_path / ".codex" / "config.toml").read_text()

    assert _run_installer(tmp_path, "--agent", "opencode").returncode == 0
    oc_cfg = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text())
    oc_opts = next(
        p["options"] for p in oc_cfg["plugins"] if p.get("package") == "@devtheops/opencode-plugin-otel"
    )
    assert oc_opts["capturePromptInLogs"] is False

    # With --capture-content: prompt logging enabled across agents
    assert _run_installer(tmp_path, "--agent", "claude", "--capture-content").returncode == 0
    claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert claude_cfg["env"]["OTEL_LOG_USER_PROMPTS"] == "1"

    assert _run_installer(tmp_path, "--agent", "gemini", "--capture-content").returncode == 0
    gemini_cfg = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    assert gemini_cfg["telemetry"]["logPrompts"] is True

    assert _run_installer(tmp_path, "--agent", "codex", "--capture-content").returncode == 0
    assert "log_user_prompt = true" in (tmp_path / ".codex" / "config.toml").read_text()

    assert _run_installer(tmp_path, "--agent", "opencode", "--capture-content").returncode == 0
    oc_cfg = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text())
    oc_opts = next(
        p["options"] for p in oc_cfg["plugins"] if p.get("package") == "@devtheops/opencode-plugin-otel"
    )
    assert oc_opts["capturePromptInLogs"] is True

    # Re-running without --capture-content removes OTEL_LOG_USER_PROMPTS cleanly
    assert _run_installer(tmp_path, "--agent", "claude").returncode == 0
    claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert claude_cfg["env"]["OTEL_LOG_USER_PROMPTS"] == "0"


def test_antigravity_hook_captures_content_when_enabled(tmp_path: Path, monkeypatch) -> None:
    proc = _run_installer(tmp_path, "--agent", "agy", "--capture-content")
    assert proc.returncode == 0, proc.stderr
    config = tmp_path / ".gemini" / "config"
    cfg = json.loads((config / "metis-agy-config.json").read_text())
    assert cfg["capture_content"] is True
    hooks = json.loads((config / "hooks.json").read_text())["metis-telemetry"]
    assert "UserPromptSubmit" in hooks

    hook = config / "metis-agy-hook.py"
    entry = runpy.run_path(str(hook))["main"]
    sent = []
    monkeypatch.setitem(entry.__globals__, "_post_json", lambda _, __, body: sent.append(body))
    ticks = iter((1_000_000_000, 2_000_000_000, 3_000_000_000, 4_000_000_000))
    monkeypatch.setitem(
        entry.__globals__,
        "time",
        SimpleNamespace(monotonic_ns=lambda: next(ticks), time_ns=lambda: 99),
    )

    prompt_payload = {
        "conversationId": "agy-sess-1",
        "modelName": "gemini-3-pro",
        "prompt": "Explain why Orca hooks work",
    }
    monkeypatch.setattr(sys, "argv", [str(hook), "UserPromptSubmit"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(prompt_payload)))
    entry()

    inv_payload = {
        "invocationNum": 0,
        "initialNumSteps": 4,
        "conversationId": "agy-sess-1",
        "modelName": "gemini-3-pro",
        "lastUserInput": "Explain why Orca hooks work",
        "response": "Because hooks fire per turn.",
    }
    for ev in ("PreInvocation", "PostInvocation"):
        monkeypatch.setattr(sys, "argv", [str(hook), ev])
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(inv_payload)))
        entry()

    tool_payload = {
        "conversationId": "agy-sess-1",
        "stepIdx": 2,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "ls -la"}},
    }
    for ev in ("PreToolUse", "PostToolUse"):
        monkeypatch.setattr(sys, "argv", [str(hook), ev])
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(tool_payload)))
        entry()

    assert len(sent) == 3
    prompt_attrs = {a["key"]: a["value"]["stringValue"] for a in sent[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] if "stringValue" in a["value"]}
    assert prompt_attrs["event.name"] == "gemini_cli.user_prompt"
    assert prompt_attrs["prompt"] == "Explain why Orca hooks work"

    inv_attrs = {a["key"]: a["value"]["stringValue"] for a in sent[1]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] if "stringValue" in a["value"]}
    assert inv_attrs["prompt"] == "Explain why Orca hooks work"
    assert inv_attrs["assistant_response"] == "Because hooks fire per turn."

    tool_attrs = {a["key"]: a["value"]["stringValue"] for a in sent[2]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["attributes"] if "stringValue" in a["value"]}
    assert tool_attrs["event.name"] == "agy.tool_call"
    assert json.loads(tool_attrs["tool_parameters"]) == {"CommandLine": "ls -la"}


def test_installer_workspace_sync_and_unified_uninstall(tmp_path: Path) -> None:
    # Seed an existing Codex config + non-Metis setting so sync pruning can be verified
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir()
    (codex_dir / "config.toml").write_text('profile = "keep_me"\n')
    assert _run_installer(tmp_path, "--agent", "codex", key="seed_key").returncode == 0
    assert "[otel]" in (codex_dir / "config.toml").read_text()

    captured_auth: list[str | None] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/v1/agent-config":
                captured_auth.append(self.headers.get("Authorization"))
                body = json.dumps(
                    {
                        "enabled_agents": ["claude_code", "opencode"],
                        "privacy_mode": "full_capture",
                        "capture_content": True,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint = f"http://127.0.0.1:{port}"
        proc = subprocess.run(
            ["bash", "-s", "--"],
            input=render_install_script(endpoint),
            text=True,
            capture_output=True,
            env={**os.environ, "HOME": str(tmp_path), "METIS_KEY": "sync_key_123", "METIS_URL": endpoint},
            check=False,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert proc.returncode == 0, proc.stderr
    assert captured_auth == ["Bearer sync_key_123"]
    assert "Full Content Capture" in proc.stdout

    # Enabled local agents got full capture configured automatically
    claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert claude_cfg["env"]["OTEL_LOG_USER_PROMPTS"] == "1"
    oc_cfg = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text())
    oc_opts = next(p["options"] for p in oc_cfg["plugins"] if p.get("package") == "@devtheops/opencode-plugin-otel")
    assert oc_opts["capturePromptInLogs"] is True

    # Disabled agent (codex) had its Metis block pruned while preserving user profile
    assert tomllib.loads((codex_dir / "config.toml").read_text()) == {"profile": "keep_me"}
    # Unconfigured agents (e.g. .gemini) were never created
    assert not (tmp_path / ".gemini").exists()

    # Unified --uninstall works with no API key and removes all Metis configs cleanly
    uninstall_proc = subprocess.run(
        ["bash", "-s", "--", "--uninstall"],
        input=render_install_script("http://localhost:8000"),
        text=True,
        capture_output=True,
        env={**os.environ, "HOME": str(tmp_path), "METIS_KEY": "", "METIS_URL": "http://localhost:8000"},
        check=False,
    )
    assert uninstall_proc.returncode == 0, uninstall_proc.stderr
    claude_after = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in claude_after.get("env", {})
    oc_after = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text())
    assert oc_after["plugins"] == []


async def test_get_agent_config_returns_org_agents_and_privacy_mode() -> None:
    org_id = uuid4()

    class _Conn:
        async def execute(self, *_args):
            return "SET"

        async def fetchrow(self, _sql, query_org_id):
            assert query_org_id == org_id
            return {"enabled_agents": ["gemini_cli", "opencode"], "privacy_mode": "full_capture"}

    class _Pool:
        def acquire(self):
            class _Ctx:
                async def __aenter__(self):
                    return _Conn()

                async def __aexit__(self, *exc):
                    return False

            return _Ctx()

    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/v1/agent-config",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "app": SimpleNamespace(state=SimpleNamespace(pool=_Pool())),
        }
    )
    resolved = ResolvedKey(
        key_id=uuid4(),
        org_id=org_id,
        default_team="Platform",
        expires_at=9999999999.0,
        privacy_mode="full_capture",
    )
    out = await get_agent_config(req, resolved=resolved)
    assert out == {
        "workspace_id": str(org_id),
        "enabled_agents": ["gemini_cli", "opencode"],
        "privacy_mode": "full_capture",
        "capture_content": True,
        "default_team": "Platform",
    }


@pytest.mark.parametrize(("agent", "relative_path", "config"), [
    ("claude", ".claude/settings.json", {"env": {
        "OTEL_RESOURCE_ATTRIBUTES": "deployment.environment=stage",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "https://external.example.test",
    }}),
    ("gemini", ".gemini/settings.json", {"telemetry": {
        "target": "gcp", "otlpEndpoint": "https://external.example.test",
        "otlpHeaders": {"tenant": "example"}, "outFile": "existing.log",
    }}),
])
def test_installer_restores_prior_agent_telemetry_after_key_rotation(tmp_path, agent, relative_path, config):
    target = tmp_path / relative_path
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(config))

    untouched = _run_installer(tmp_path, "--agent", agent, "--uninstall")
    assert untouched.returncode == 0, untouched.stderr
    assert json.loads(target.read_text()) == config

    for key in ("test_initial", "test_rotated"):
        installed = _run_installer(tmp_path, "--agent", agent, "--team", "Core", key=key)
        assert installed.returncode == 0, installed.stderr
    removed = _run_installer(tmp_path, "--agent", agent, "--uninstall", key="")
    assert removed.returncode == 0, removed.stderr
    assert json.loads(target.read_text()) == config


def test_copilot_installer_keeps_service_identity_out_of_the_shell(tmp_path):
    result = _run_installer(tmp_path, "--agent", "copilot")
    assert result.returncode == 0, result.stderr
    assert "OTEL_SERVICE_NAME" not in (tmp_path / ".zshrc").read_text()


def test_mdm_first_write_grants_directory_traversal_and_keeps_state_private(tmp_path, monkeypatch):
    group = grp.getgrgid(os.getegid())
    monkeypatch.setenv("METIS_MDM", "1")
    monkeypatch.setenv("METIS_CONFIG_GROUP", group.gr_name)
    path = tmp_path / "managed" / "settings.json"
    update_managed_settings(
        path, {}, "fixture", {("telemetry", "enabled"): True}, uninstall=False, legacy_owned=False,
    )
    state = path.with_name("settings.json.metis-fixture.json")
    assert path.parent.stat().st_gid == path.stat().st_gid == group.gr_gid
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o750
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert stat.S_IMODE(state.stat().st_mode) == 0o600


@pytest.mark.parametrize(("agent", "path", "config"), [
    ("claude", ".claude/settings.json", {"env": None}),
    ("gemini", ".gemini/settings.json", {"telemetry": None}),
    ("gemini", ".gemini/settings.json", {"telemetry": {"otlpHeaders": None, "other": "keep"}}),
    ("copilot", ".config/Code/User/settings.json", {"github.copilot.chat.otel.headers": None}),
])
def test_installer_handles_null_sections_and_restores_them(tmp_path, agent, path, config):
    if agent == "copilot" and sys.platform == "darwin":
        path = "Library/Application Support/Code/User/settings.json"
    target = tmp_path / path
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(config))
    for _ in range(2):
        installed = _run_installer(tmp_path, "--agent", agent)
        assert installed.returncode == 0, installed.stderr
    if agent == "claude":
        env = json.loads(target.read_text())["env"]
        assert "OTEL_RESOURCE_ATTRIBUTES" not in env
    removed = _run_installer(tmp_path, "--agent", agent, "--uninstall", key="")
    assert removed.returncode == 0, removed.stderr
    assert json.loads(target.read_text()) == config



def test_interrupted_installer_rotation_can_still_be_uninstalled(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    original = {"telemetry": {"enabled": False}}
    first = {("telemetry", "enabled"): True, ("telemetry", "otlpEndpoint"): "https://previous.example.test"}
    second = {**first, ("telemetry", "otlpEndpoint"): "https://updated.example.test"}
    update_managed_settings(path, original, "fixture", first, uninstall=False, legacy_owned=False)
    real_write = install_files.write_config

    def interrupted_write(target, *args, **kwargs):
        if target == path:
            raise OSError("interrupted right before replacing the active configuration")
        real_write(target, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(install_files, "write_config", interrupted_write)
        with pytest.raises(OSError, match="interrupted"):
            update_managed_settings(
                path, json.loads(path.read_text()), "fixture", second, uninstall=False, legacy_owned=False,
            )

    update_managed_settings(
        path, json.loads(path.read_text()), "fixture", second, uninstall=True, legacy_owned=False,
    )
    assert json.loads(path.read_text()) == {"telemetry": {"enabled": False}}
    assert not path.with_name("settings.json.metis-fixture.json").exists()


def test_managed_installer_serializes_config_reads_and_state_updates(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    original = {"telemetry": {"enabled": False}}
    path.write_text(json.dumps(original))
    first_waiting = threading.Event()
    allow_first = threading.Event()
    second_attempted = threading.Event()
    second_read = threading.Event()
    errors = []
    old_write = install_files.write_config
    old_flock = install_files.fcntl.flock

    def write(target, *args, **kwargs):
        if target == path and threading.current_thread().name == "first-rotation":
            first_waiting.set()
            assert allow_first.wait(timeout=5)
        return old_write(target, *args, **kwargs)

    def flock(fd, flags):
        if threading.current_thread().name == "second-rotation":
            second_attempted.set()
        return old_flock(fd, flags)

    def rotate(endpoint, *, uninstall=False):
        with install_files.lock_managed_config(path, create=not uninstall):
            config = json.loads(install_files.read_config(path))
            if threading.current_thread().name == "second-rotation":
                second_read.set()
            update_managed_settings(
                path, config, "fixture", {("telemetry", "otlpEndpoint"): endpoint},
                uninstall=uninstall, legacy_owned=False,
            )

    def run(endpoint):
        try:
            rotate(endpoint)
        except (AssertionError, OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(exc)

    monkeypatch.setattr(install_files, "write_config", write)
    monkeypatch.setattr(install_files.fcntl, "flock", flock)
    first = threading.Thread(target=run, args=("https://first.example.test",), name="first-rotation")
    second = threading.Thread(target=run, args=("https://second.example.test",), name="second-rotation")
    first.start()
    try:
        assert first_waiting.wait(timeout=5)
        second.start()
        assert second_attempted.wait(timeout=5)
        assert not second_read.is_set()
    finally:
        allow_first.set()
        first.join(timeout=5)
        if second.ident is not None:
            second.join(timeout=5)
    assert not first.is_alive() and not second.is_alive() and not errors
    assert second_read.is_set()
    assert json.loads(path.read_text())["telemetry"]["otlpEndpoint"] == "https://second.example.test"
    rotate("", uninstall=True)
    assert json.loads(path.read_text()) == original


def test_shell_agent_launchers_isolate_credentials_and_upgrade_existing_blocks(tmp_path):
    rc = tmp_path / ".zshrc"
    rc.write_text(
        'export UNRELATED=keep\n'
        '# >>> metis-copilot >>>\n'
        'export COPILOT_OTEL_ENABLED=true\n'
        'export OTEL_EXPORTER_OTLP_ENDPOINT=https://copilot.example.test\n'
        'export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer fixture_copilot"\n'
        '# <<< metis-copilot <<<\n'
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for agent in ("copilot", "cline"):
        binary = bindir / agent
        binary.write_text(
            '#!/bin/bash\n'
            'printf "%s\\n" "$1" "${OTEL_EXPORTER_OTLP_ENDPOINT:-unset}" '
            '"${OTEL_EXPORTER_OTLP_HEADERS:-unset}" "${CLINE_OTEL_EXPORTER_OTLP_ENDPOINT:-unset}" '
            '"${CLINE_OTEL_EXPORTER_OTLP_HEADERS:-unset}"\n'
        )
        binary.chmod(0o700)

    result = _run_installer(tmp_path, "--agent", "cline", "--endpoint", "https://cline.example.test", key="fixture_cline")
    assert result.returncode == 0, result.stderr

    command = (
        'source "$1" && '
        'test "$UNRELATED" = keep && test -z "${OTEL_EXPORTER_OTLP_ENDPOINT+x}" && '
        'test -z "${OTEL_EXPORTER_OTLP_HEADERS+x}" && test -z "${CLINE_OTEL_EXPORTER_OTLP_HEADERS+x}" && '
        'alias copilot >/dev/null && alias cline >/dev/null && '
        'metis-copilot "arg with spaces" && metis-cline cline "another arg"'
    )
    for shell in ("bash", "zsh"):
        if shutil.which(shell) is None:
            continue
        session = subprocess.run(
            [shell, "-c", command, shell, str(rc)], env={"PATH": f"{bindir}:{os.defpath}"},
            capture_output=True, text=True, check=True,
        )
        assert session.stdout.splitlines() == [
            "arg with spaces", "https://copilot.example.test", "Authorization=Bearer fixture_copilot", "unset", "unset",
            "another arg", "unset", "unset", "https://cline.example.test", "Authorization=Bearer fixture_cline",
        ]

    removed = _run_installer(tmp_path, "--agent", "cline", "--uninstall")
    assert removed.returncode == 0, removed.stderr
    assert "metis-cline" not in rc.read_text()
    assert "metis-copilot()" in rc.read_text()


def test_copilot_mdm_writes_supported_schema_and_upgrades_legacy_config(tmp_path):
    target = tmp_path / "managed-settings.json"
    origin = "https://metis.example.test"
    script = render_install_script(origin).replace(
        "/Library/Application Support/GitHubCopilot/managed-settings.json", str(target),
    ).replace("/etc/github-copilot/managed-settings.json", str(target))
    existing = {"telemetry": {"headers": {"X-Existing": "keep"}, "protocol": "http/json"}}
    target.write_text(json.dumps(existing))
    install_files.update_managed_settings(
        target, json.loads(target.read_text()), "copilot-mdm",
        {("telemetry", "otlpEndpoint"): origin, ("telemetry", "otlpProtocol"): "otlp-http",
         ("telemetry", "otlpHeaders", "Authorization"): "Bearer fixture_legacy"},
        uninstall=False, legacy_owned=False,
    )
    env = {**os.environ, "HOME": str(tmp_path), "METIS_KEY": "fixture_mdm", "METIS_URL": origin}
    args = ["bash", "-s", "--", "--agent", "copilot", "--mdm"]
    subprocess.run(args, input=script, text=True, capture_output=True, env=env, check=True)
    assert json.loads(target.read_text())["telemetry"] == {
        "enabled": True, "endpoint": origin, "protocol": "http/protobuf",
        "headers": {"X-Existing": "keep", "Authorization": "Bearer fixture_mdm"},
        "captureContent": False, "capture": {"identity": True},
    }
    subprocess.run([*args, "--uninstall"], input=script, text=True, capture_output=True, env=env, check=True)
    assert json.loads(target.read_text()) == existing


def test_installer_collector_mode_syncs_upstream_and_configures_loopback(tmp_path: Path) -> None:
    sync_calls: list[str] = []

    class _SyncHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            sync_calls.append(self.path)
            if self.path == "/v1/agent-config":
                body = json.dumps({
                    "enabled_agents": ["claude_code", "codex"],
                    "privacy_mode": "privacy_first",
                    "capture_content": False,
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _SyncHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        upstream = f"http://127.0.0.1:{server.server_address[1]}"
        bindir = tmp_path / "bin"
        bindir.mkdir()
        log_file = tmp_path / "metis_cli_calls.log"
        fake_cli = bindir / "metis"
        fake_cli.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s|%s\\n" "$*" "${{METIS_KEY:-}}" >> "{log_file}"\n',
            encoding="utf-8",
        )
        fake_cli.chmod(0o700)

        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "PATH": f"{bindir}:{os.defpath}",
            "METIS_KEY": "mt_live_collector_test_key",
            "METIS_URL": upstream,
        }
        proc = subprocess.run(
            ["bash", "-s", "--", "--collector", "--collector-port", "4319"],
            input=render_install_script(upstream),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert sync_calls == ["/v1/agent-config"]

        claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
        assert claude_cfg["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:4319"

        codex_cfg = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
        assert 'endpoint = "http://127.0.0.1:4319/v1/logs"' in codex_cfg

        cli_lines = log_file.read_text(encoding="utf-8").splitlines()
        assert f"collector init --upstream-url {upstream} --listen-port 4319|mt_live_collector_test_key" in cli_lines
        assert "collector install-service|mt_live_collector_test_key" in cli_lines

        # Failed readiness must preserve working settings on a port change.
        fake_cli.write_text(
            "#!/usr/bin/env bash\n"
            'if [[ "$2" == "install-service" ]]; then exit 1; fi\n'
            f'printf "%s|%s\\n" "$*" "${{METIS_KEY:-}}" >> "{log_file}"\n',
            encoding="utf-8",
        )
        failure = subprocess.run(
            ["bash", "-s", "--", "--collector", "--collector-port", "4321"],
            input=render_install_script(upstream), text=True, capture_output=True, env=env,
            check=False,
        )
        assert failure.returncode != 0
        assert (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8") == codex_cfg

        # Uninstall invokes uninstall-service and removes agent configs
        uninstall_proc = subprocess.run(
            ["bash", "-s", "--", "--collector", "--uninstall"],
            input=render_install_script(upstream),
            text=True,
            capture_output=True,
            env={**env, "METIS_KEY": ""},
            check=False,
        )
        assert uninstall_proc.returncode == 0, uninstall_proc.stderr
        assert "collector uninstall-service|" in log_file.read_text(encoding="utf-8").splitlines()
        assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in json.loads(
            (tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8")
        ).get("env", {})
    finally:
        server.shutdown()
        server.server_close()


def test_installer_collector_without_cli_and_port_validation(tmp_path: Path) -> None:
    bad_port = _run_installer(tmp_path, "--agent", "claude", "--collector", "--collector-port", "80")
    assert bad_port.returncode != 0
    assert "1024 and 65535" in bad_port.stderr
    assert not (tmp_path / ".claude").exists()

    non_numeric = _run_installer(tmp_path, "--agent", "claude", "--collector", "--collector-port", "abc")
    assert non_numeric.returncode != 0
    assert "1024 and 65535" in non_numeric.stderr

    # Missing CLI must leave agent settings untouched.
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin",
        "METIS_KEY": "mt_live_no_cli_test_key",
        "METIS_URL": "http://localhost:8000",
    }
    proc = subprocess.run(
        ["bash", "-s", "--", "--agent", "claude", "--collector", "--collector-port", "4320"],
        input=render_install_script("http://localhost:8000"),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode != 0
    assert "Install the metis CLI" in proc.stderr
    assert "uv tool install" in proc.stderr
    assert not (tmp_path / ".claude" / "settings.json").exists()


async def test_windows_collector_installer_response_and_contents() -> None:
    response = await get_windows_collector_script()
    assert response.headers["X-Metis-Installer-Version"] == __version__
    assert response.headers["X-Metis-Installer-SHA256"] == hashlib.sha256(response.body).hexdigest()
    assert response.headers["Content-Disposition"] == 'attachment; filename="install-metis-collector.ps1"'

    script = render_windows_collector_script("https://metis.example.com")
    default_endpoint_lines = [
        line.strip()
        for line in script.splitlines()
        if "[string]$Endpoint =" in line
    ]
    assert default_endpoint_lines == [
        "[string]$Endpoint = $(if ($env:METIS_URL) { $env:METIS_URL } else { 'https://metis.example.com' }),"
    ]
    assert "http://127.0.0.1:$Port" in script
    assert "/v1/agent-config" in script
    assert "collector" in script
    assert "install-service" in script
    assert "uninstall-service" in script
    assert "uv tool install" in script
