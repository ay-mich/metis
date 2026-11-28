from __future__ import annotations

import ast
import os
import re
import subprocess
from pathlib import Path

from metis.ingest.installer import render_install_script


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
