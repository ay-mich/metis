from __future__ import annotations

import ast
import hashlib
import os
import re
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from metis import __version__
from metis.ingest.installer import get_install_script, render_install_script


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
    assert 'headers = { Authorization = "Bearer mt_live_test_codex_key" }' in content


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
