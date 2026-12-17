"""Exercise PR routing and failure propagation without Docker or GitHub access."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / ".github" / "security"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="CI uses Bash")


def _load_scan_secrets():
    spec = importlib.util.spec_from_file_location("scan_secrets", SCRIPTS / "scan-secrets.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_secrets"] = module
    spec.loader.exec_module(module)
    return module


def test_pr_routing(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    output = tmp_path / "outputs"
    env.update(
        RUNNER_TEMP=str(tmp_path),
        GITHUB_OUTPUT=str(output),
        GITHUB_EVENT_NAME="pull_request",
    )

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True)

    def scope(*files):
        for name in files:
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
            git("add", "--", name)
        git(
            "-c",
            "user.name=CI",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        )
        output.write_text("")
        subprocess.run(
            ["bash", SCRIPTS / "pr-scope.sh"], cwd=tmp_path, env=env, check=True
        )
        return output.read_text().splitlines()

    git("init", "-q")
    assert scope("base") == []  # With no base the workflow runs both checks.
    assert scope("README.md") == ["docker=false", "recovery=false"]
    assert scope("frontend/src/index.ts") == ["docker=true", "recovery=false"]
    assert scope("backend/tests/test_sample.py") == ["docker=false", "recovery=true"]
    assert scope("frontend/tests/view.mjs", "backend/metis/app.py") == [
        "docker=true",
        "recovery=true",
    ]
    assert scope("unknown") == ["docker=true", "recovery=true"]
    git("mv", "unknown", "CONTRIBUTING.md")
    assert scope("CHANGELOG.md") == ["docker=true", "recovery=true"]


@pytest.mark.parametrize(("image", "zap"), [(0, 0), (1, 0), (0, 1), (1, 1)])
def test_both_scans_must_succeed(tmp_path, image, zap):
    scripts = tmp_path / ".github/security"
    scripts.mkdir(parents=True)
    for name, code in [("scan-images", image), ("zap-baseline", zap)]:
        (scripts / f"{name}.sh").write_text(f"touch {name}\nexit {code}\n")
    result = subprocess.run(
        ["bash", SCRIPTS / "check-image.sh"],
        cwd=tmp_path,
        env={**os.environ, "RUNNER_TEMP": str(tmp_path)},
        check=False,
    )
    assert (tmp_path / "scan-images").exists() and (tmp_path / "zap-baseline").exists()
    assert result.returncode == (image or zap)


def test_scan_secrets_respects_inline_allowlist(tmp_path):
    scan_secrets = _load_scan_secrets()
    args = scan_secrets.build_gitleaks_args("/repo", [], [], tmp_path, "dir")
    assert "--ignore-gitleaks-allow" not in args
    assert "dir" in args


@pytest.mark.parametrize(
    ("argv", "expected_modes"),
    [
        (["--mode", "worktree"], ["dir"]),
        (["--mode", "history"], ["git"]),
        ([], ["git", "dir"]),
    ],
)
def test_scan_secrets_mode_selection(monkeypatch, tmp_path, argv, expected_modes):
    scan_secrets = _load_scan_secrets()
    seen_modes: list[str] = []

    monkeypatch.setattr(scan_secrets, "_copy_worktree", lambda _repo, _scratch: None)
    monkeypatch.setattr(
        scan_secrets,
        "scan",
        lambda _target, _report_dir, mode: seen_modes.append(mode) or 0,
    )
    monkeypatch.chdir(tmp_path)

    assert scan_secrets.main(argv) == 0
    assert seen_modes == expected_modes
