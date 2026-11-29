from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


GITLEAKS = (
    "ghcr.io/gitleaks/gitleaks:v8.30.1"
    "@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
)


def scan(target: Path, report_dir: Path, mode: str) -> int:
    report = report_dir / f"{mode}.json"
    args = [
        "docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
        "-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory",
        "-e", "GIT_CONFIG_VALUE_0=/repo", "-v", f"{target}:/repo:ro",
        "-v", f"{report_dir}:/reports", "-w", "/repo", GITLEAKS, mode,
        "--config", "/repo/.gitleaks.toml", "--redact=100", "--no-banner",
        "--ignore-gitleaks-allow", "--report-format", "json", "--report-path", f"/reports/{mode}.json",
    ]
    if mode == "git":
        args.append("--log-opts=--all")
    status = subprocess.run([*args, "."], check=False).returncode
    if status and report.is_file():
        for item in json.loads(report.read_text()) or []:
            print(f"{item['RuleID']} {item['File']}:{item['StartLine']}")
    return status


def main() -> int:
    repo = Path.cwd().resolve()
    tracked = subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"])
    with TemporaryDirectory() as temp:
        report_dir = Path(temp) / "reports"
        report_dir.mkdir()
        scratch = Path(temp) / "tree"
        scratch.mkdir()
        for name in set(tracked.split(b"\0")) - {b""}:
            source = repo / os.fsdecode(name)
            if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(repo):
                continue
            target = scratch / source.relative_to(repo)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target, follow_symlinks=False)
        history_status = scan(repo, report_dir, "git")
        worktree_status = scan(scratch, report_dir, "dir")
    return history_status or worktree_status


if __name__ == "__main__":
    raise SystemExit(main())
