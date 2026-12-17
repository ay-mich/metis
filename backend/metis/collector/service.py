"""Background service definition and OS installer helpers for the Metis collector."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from metis.collector.config import (
    CollectorConfig,
    ensure_private_dir,
    write_private_file,
)

LAUNCHD_LABEL = "dev.metis.collector"
SYSTEMD_UNIT_NAME = "metis-collector.service"
WINDOWS_TASK_NAME = "MetisCollector"


def _resolve_executable(executable: str | None = None) -> list[str]:
    if executable:
        return [executable]
    found = shutil.which("metis")
    if found:
        return [found]
    return [sys.executable, "-m", "metis.cli"]


def render_launchd_plist(
    config: CollectorConfig,
    *,
    executable: str | None = None,
) -> str:
    """Render a macOS launchd user agent plist for the Metis collector."""
    cmd = [
        *_resolve_executable(executable),
        "collector",
        "run",
        "--data-dir",
        str(config.data_dir),
    ]
    log_path = config.data_dir / "collector.log"
    args_xml = "\n".join(f"        <string>{xml_escape(part)}</string>" for part in cmd)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        "    <key>Label</key>\n"
        f"    <string>{xml_escape(LAUNCHD_LABEL)}</string>\n"
        "    <key>ProgramArguments</key>\n"
        "    <array>\n"
        f"{args_xml}\n"
        "    </array>\n"
        "    <key>RunAtLoad</key>\n"
        "    <true/>\n"
        "    <key>KeepAlive</key>\n"
        "    <true/>\n"
        "    <key>StandardOutPath</key>\n"
        f"    <string>{xml_escape(str(log_path))}</string>\n"
        "    <key>StandardErrorPath</key>\n"
        f"    <string>{xml_escape(str(log_path))}</string>\n"
        "</dict>\n"
        "</plist>\n"
    )


def render_systemd_unit(
    config: CollectorConfig,
    *,
    executable: str | None = None,
) -> str:
    """Render a Linux systemd --user service unit for the Metis collector."""
    cmd = [
        *_resolve_executable(executable),
        "collector",
        "run",
        "--data-dir",
        str(config.data_dir),
    ]
    exec_start = " ".join(shlex.quote(part) for part in cmd)
    return (
        "[Unit]\n"
        "Description=Metis Local OTLP Collector\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_start}\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_windows_task_script(
    config: CollectorConfig,
    *,
    executable: str | None = None,
) -> str:
    """Render a PowerShell script registering a Windows Scheduled Task for the collector."""
    cmd = _resolve_executable(executable)
    exe = cmd[0]
    args = [*cmd[1:], "collector", "run", "--data-dir", str(config.data_dir)]
    arg_str = " ".join(f'"{part}"' if " " in part else part for part in args)
    return (
        f"$TaskName = {_ps_quote(WINDOWS_TASK_NAME)}\n"
        f"$Action = New-ScheduledTaskAction -Execute {_ps_quote(exe)} -Argument {_ps_quote(arg_str)}\n"
        "$Trigger = New-ScheduledTaskTrigger -AtLogOn\n"
        "$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)\n"
        "Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null\n"
        "Start-ScheduledTask -TaskName $TaskName\n"
    )


def _service_file_path(
    config: CollectorConfig, platform_name: str, home_dir: Path
) -> Path:
    if platform_name == "darwin":
        return home_dir / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    if platform_name.startswith("linux"):
        return home_dir / ".config" / "systemd" / "user" / SYSTEMD_UNIT_NAME
    if platform_name in ("win32", "windows"):
        return config.data_dir / "install-metis-collector.ps1"
    raise ValueError(f"Unsupported platform for service installation: {platform_name}")


def install_service(
    config: CollectorConfig,
    *,
    platform_name: str | None = None,
    executable: str | None = None,
    home_dir: Path | None = None,
    dry_run: bool = False,
) -> Path:
    """Install and enable the user-level background collector service."""
    target_platform = (platform_name or sys.platform).lower()
    resolved_home = (home_dir or Path.home()).expanduser()
    service_path = _service_file_path(config, target_platform, resolved_home)
    ensure_private_dir(config.data_dir)

    if target_platform == "darwin":
        content = render_launchd_plist(config, executable=executable)
        service_path.parent.mkdir(parents=True, exist_ok=True)
        write_private_file(service_path, content, mode=0o600)
        if not dry_run:
            domain = f"gui/{os.getuid()}"
            subprocess.run(
                ["launchctl", "bootout", domain, str(service_path)], check=False
            )
            subprocess.run(
                ["launchctl", "bootstrap", domain, str(service_path)], check=True
            )
        return service_path

    if target_platform.startswith("linux"):
        content = render_systemd_unit(config, executable=executable)
        service_path.parent.mkdir(parents=True, exist_ok=True)
        write_private_file(service_path, content, mode=0o600)
        if not dry_run:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(
                ["systemctl", "--user", "enable", SYSTEMD_UNIT_NAME], check=True
            )
            subprocess.run(
                ["systemctl", "--user", "restart", SYSTEMD_UNIT_NAME], check=True
            )
        return service_path

    if target_platform in ("win32", "windows"):
        content = render_windows_task_script(config, executable=executable)
        write_private_file(service_path, content, mode=0o600)
        if not dry_run:
            subprocess.run(
                [
                    "powershell",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(service_path),
                ],
                check=True,
            )
        return service_path

    raise ValueError(
        f"Unsupported platform for service installation: {target_platform}"
    )


def uninstall_service(
    config: CollectorConfig,
    *,
    platform_name: str | None = None,
    home_dir: Path | None = None,
    dry_run: bool = False,
) -> Path | None:
    """Disable and remove the user-level background collector service."""
    target_platform = (platform_name or sys.platform).lower()
    resolved_home = (home_dir or Path.home()).expanduser()
    service_path = _service_file_path(config, target_platform, resolved_home)

    if target_platform == "darwin":
        if not dry_run:
            domain = f"gui/{os.getuid()}"
            subprocess.run(
                ["launchctl", "bootout", domain, str(service_path)], check=False
            )
        if service_path.exists():
            service_path.unlink()
            return service_path
        return None

    if target_platform.startswith("linux"):
        if not dry_run:
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT_NAME],
                check=False,
            )
        if service_path.exists():
            service_path.unlink()
            if not dry_run:
                subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
            return service_path
        return None

    if target_platform in ("win32", "windows"):
        if not dry_run:
            subprocess.run(
                [
                    "powershell",
                    "-Command",
                    f"Unregister-ScheduledTask -TaskName {_ps_quote(WINDOWS_TASK_NAME)} -Confirm:$false",
                ],
                check=False,
            )
        if service_path.exists():
            service_path.unlink()
            return service_path
        return None

    raise ValueError(f"Unsupported platform for service removal: {target_platform}")
