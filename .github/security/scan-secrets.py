from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

GITLEAKS = (
    "ghcr.io/gitleaks/gitleaks:v8.30.1"
    "@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
)


def _worktree_git_paths(repo: Path) -> list[Path]:
    """Return external git metadata directories when scanning a linked worktree."""
    if not (repo / ".git").is_file():
        return []
    paths: list[Path] = []
    for flag in ("--git-dir", "--git-common-dir"):
        raw = subprocess.check_output(
            ["git", "rev-parse", flag], cwd=repo, text=True
        ).strip()
        resolved = (repo / raw).resolve()
        if resolved != repo and not resolved.is_relative_to(repo) and resolved not in paths:
            paths.append(resolved)
    return paths


def build_gitleaks_args(
    container_repo: str,
    git_config_env: list[str],
    mounts: list[str],
    report_dir: Path,
    mode: str,
) -> list[str]:
    """Construct the dockerized gitleaks invocation for a directory or git history scan."""
    args = [
        "docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
        *git_config_env,
        *mounts,
        "-v", f"{report_dir}:/reports", "-w", container_repo, GITLEAKS, mode,
        "--config", f"{container_repo}/.gitleaks.toml", "--redact=100", "--no-banner",
        "--report-format", "json", "--report-path", f"/reports/{mode}.json",
    ]
    if mode == "git":
        args.append("--log-opts=--all -m")
    return [*args, "."]


def scan(target: Path, report_dir: Path, mode: str) -> int:
    report = report_dir / f"{mode}.json"
    extra_git_dirs = _worktree_git_paths(target) if mode == "git" else []
    if extra_git_dirs:
        # Linked worktrees reference a gitdir/commondir outside the worktree root;
        # mount both the worktree and external git dirs at matching container paths.
        container_repo = str(target)
        mounts = ["-v", f"{target}:{container_repo}:ro"]
        for git_path in extra_git_dirs:
            if not any(git_path.is_relative_to(p) for p in extra_git_dirs if p != git_path):
                mounts.extend(["-v", f"{git_path}:{git_path}:ro"])
        safe_dirs = [container_repo, *(str(p) for p in extra_git_dirs)]
    else:
        container_repo = "/repo"
        mounts = ["-v", f"{target}:/repo:ro"]
        safe_dirs = [container_repo]

    git_config_env: list[str] = ["-e", f"GIT_CONFIG_COUNT={len(safe_dirs)}"]
    for idx, safe_dir in enumerate(safe_dirs):
        git_config_env.extend([
            "-e", f"GIT_CONFIG_KEY_{idx}=safe.directory",
            "-e", f"GIT_CONFIG_VALUE_{idx}={safe_dir}",
        ])

    args = build_gitleaks_args(container_repo, git_config_env, mounts, report_dir, mode)
    status = subprocess.run(args, check=False).returncode
    if status and report.is_file():
        for item in json.loads(report.read_text()) or []:
            print(f"{item['RuleID']} {item['File']}:{item['StartLine']}")
    return status


def _copy_worktree(repo: Path, scratch: Path) -> None:
    tracked = subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"])
    for name in set(tracked.split(b"\0")) - {b""}:
        source = repo / os.fsdecode(name)
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(repo):
            continue
        target = scratch / source.relative_to(repo)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target, follow_symlinks=False)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan repository working tree and/or history.")
    parser.add_argument(
        "--mode",
        choices=("all", "worktree", "history"),
        default="all",
        help="Select working-tree scan, git-history scan, or both (default: all).",
    )
    parsed = parser.parse_args(argv)
    repo = Path.cwd().resolve()
    with TemporaryDirectory() as temp:
        report_dir = Path(temp) / "reports"
        report_dir.mkdir()
        history_status = 0
        worktree_status = 0
        if parsed.mode in {"all", "history"}:
            history_status = scan(repo, report_dir, "git")
        if parsed.mode in {"all", "worktree"}:
            scratch = Path(temp) / "tree"
            scratch.mkdir()
            _copy_worktree(repo, scratch)
            worktree_status = scan(scratch, report_dir, "dir")
    return history_status or worktree_status


if __name__ == "__main__":
    raise SystemExit(main())
