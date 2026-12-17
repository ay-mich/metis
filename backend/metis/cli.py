"""Metis command-line interface for managing the local OTLP collector."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from metis import __version__
from metis.collector.config import (
    AGENT_CONFIG_CACHE_FILENAME,
    INGEST_KEY_FILENAME,
    CollectorConfig,
    ensure_control_token,
    ensure_queue_key,
    init_collector_dir,
    load_config,
    load_secret,
)
from metis.collector.server import create_collector_app
from metis.collector.service import install_service, uninstall_service
from metis.collector.storage import EncryptedDiskQueue


def _default_data_dir() -> Path:
    return Path.home() / ".metis" / "collector"


def _read_ingest_key_from_env_or_prompt(*, required: bool = True) -> str | None:
    env_key = os.environ.get("METIS_KEY", "").strip()
    if env_key:
        return env_key
    if not sys.stdin.isatty():
        if required:
            raise ValueError(
                "Ingest key required via METIS_KEY environment variable in non-interactive mode"
            )
        return None
    entered = getpass.getpass("Metis ingest key: ").strip()
    if required and not entered:
        raise ValueError("Ingest key must not be empty")
    return entered or None


def _control_base_url(config: CollectorConfig) -> str:
    host = config.listen_host.strip()
    if host == "0.0.0.0":
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{config.listen_port}"


def _control_request(
    config: CollectorConfig,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    token = ensure_control_token(config)
    url = f"{_control_base_url(config)}{path}"
    headers = {"X-Metis-Control-Token": token}
    with httpx.Client(
        timeout=timeout, follow_redirects=False, trust_env=False
    ) as client:
        resp = client.request(method, url, headers=headers, json=json_body)
        resp.raise_for_status()
        return dict(resp.json())


def _offline_status_snapshot(config: CollectorConfig) -> dict[str, Any]:
    has_ingest_key = load_secret(config, INGEST_KEY_FILENAME) is not None
    queue_key = ensure_queue_key(config)
    queue = EncryptedDiskQueue(
        config.data_dir,
        queue_key,
        max_buffer_bytes=config.max_buffer_bytes,
        max_retention_days=config.max_retention_days,
        eviction_policy=config.eviction_policy,
    )
    try:
        stats = queue.stats()
        db_bytes = queue.db_size_bytes()
    finally:
        queue.close()

    return {
        "collector_id": config.collector_id,
        "collector_version": __version__,
        "daemon_running": False,
        "state": "stopped",
        "deployment_mode": config.deployment_mode,
        "upstream_url": config.upstream_url,
        "listen_host": config.listen_host,
        "listen_port": config.listen_port,
        "key_configured": has_ingest_key,
        "consecutive_failures": 0,
        "last_success_at": stats.last_delivery_at,
        "last_error": None,
        "uptime_sec": 0.0,
        "queue": {
            "queued_batches": stats.queued_batches,
            "queued_events": stats.queued_events,
            "queued_bytes": stats.queued_bytes,
            "max_buffer_bytes": stats.max_buffer_bytes,
            "buffer_utilization_pct": stats.buffer_utilization_pct,
            "oldest_queued_at": stats.oldest_queued_at,
            "oldest_event_ts": stats.oldest_event_ts,
            "total_enqueued_events": stats.total_enqueued_events,
            "total_delivered_events": stats.total_delivered_events,
            "total_dropped_events": stats.total_dropped_events,
            "evictions_size": stats.evictions_size,
            "evictions_ttl": stats.evictions_ttl,
            "auth_errors": stats.auth_errors,
            "outage_started_at": stats.outage_started_at,
            "last_delivery_at": stats.last_delivery_at,
        },
        "_db_size_bytes": db_bytes,
    }


def _offline_diagnostics_snapshot(config: CollectorConfig) -> dict[str, Any]:
    snap = _offline_status_snapshot(config)
    db_bytes = snap.pop("_db_size_bytes", 0)
    cache_path = config.data_dir / AGENT_CONFIG_CACHE_FILENAME
    snap["config"] = {
        "data_dir": str(config.data_dir),
        "use_os_keyring": config.use_os_keyring,
        "eviction_policy": config.eviction_policy,
        "max_retention_days": config.max_retention_days,
        "buffer_warning_pct": config.buffer_warning_pct,
        "degraded_failure_threshold": config.degraded_failure_threshold,
        "degraded_probe_interval_sec": config.degraded_probe_interval_sec,
        "replay_max_batches_per_sec": config.replay_max_batches_per_sec,
        "heartbeat_interval_sec": config.heartbeat_interval_sec,
        "hostname": config.hostname,
        "developer_identifier": config.developer_identifier,
    }
    snap["storage"] = {
        "db_size_bytes": db_bytes,
        "agent_config_cached": cache_path.exists(),
    }
    return snap


def _print_output(data: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2))
        return
    for key, val in data.items():
        if isinstance(val, dict):
            print(f"{key}:")
            for sub_k, sub_v in val.items():
                print(f"  {sub_k}: {sub_v}")
        else:
            print(f"{key}: {val}")


def _cmd_init(args: argparse.Namespace) -> int:
    ingest_key = _read_ingest_key_from_env_or_prompt(required=True)
    assert ingest_key is not None
    config, _ = init_collector_dir(
        args.data_dir,
        upstream_url=args.upstream_url,
        ingest_key=ingest_key,
        deployment_mode=args.mode,
        listen_host=args.listen_host,
        listen_port=args.listen_port,
        allow_non_loopback=args.allow_non_loopback,
        developer_identifier=args.developer_identifier,
        use_os_keyring=args.use_os_keyring,
        force=args.force,
    )
    summary = {
        "collector_id": config.collector_id,
        "data_dir": str(config.data_dir),
        "upstream_url": config.upstream_url,
        "listen": f"http://{config.listen_host}:{config.listen_port}",
        "deployment_mode": config.deployment_mode,
        "key_configured": True,
    }
    _print_output(summary, as_json=args.json)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    ingest_key = (
        load_secret(config, INGEST_KEY_FILENAME)
        or os.environ.get("METIS_KEY", "").strip()
    )
    if not ingest_key:
        raise ValueError(
            "Ingest key not found. Run 'metis collector init' or set METIS_KEY."
        )
    control_token = ensure_control_token(config)
    app = create_collector_app(
        config,
        ingest_key=ingest_key,
        control_token=control_token,
    )
    uvicorn.run(
        app,
        host=config.listen_host,
        port=config.listen_port,
        log_level=args.log_level,
        proxy_headers=False,
    )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    try:
        data = _control_request(config, "GET", "/_metis/v1/status")
    except (httpx.HTTPError, OSError):
        data = _offline_status_snapshot(config)
        data.pop("_db_size_bytes", None)
    _print_output(data, as_json=args.json)
    return 0


def _cmd_pause(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    data = _control_request(config, "POST", "/_metis/v1/pause")
    _print_output(data, as_json=args.json)
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    new_key: str | None = None
    if args.update_key:
        new_key = _read_ingest_key_from_env_or_prompt(required=True)
    body = {"ingest_key": new_key} if new_key is not None else None
    data = _control_request(config, "POST", "/_metis/v1/resume", json_body=body)
    _print_output(data, as_json=args.json)
    return 0


def _cmd_flush(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    data = _control_request(
        config,
        "POST",
        "/_metis/v1/flush",
        json_body={"timeout_sec": args.timeout},
        timeout=max(5.0, args.timeout + 5.0),
    )
    _print_output(data, as_json=args.json)
    return 0


def _cmd_diagnostics(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    try:
        data = _control_request(config, "GET", "/_metis/v1/diagnostics")
    except (httpx.HTTPError, OSError):
        data = _offline_diagnostics_snapshot(config)
    _print_output(data, as_json=args.json)
    return 0


def _cmd_install_service(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    path = install_service(config, dry_run=args.dry_run)
    if not args.dry_run:
        for _ in range(20):
            try:
                status = _control_request(
                    config, "GET", "/_metis/v1/status", timeout=0.5
                )
                if (
                    status.get("daemon_running")
                    and status.get("collector_id") == config.collector_id
                    and status.get("listen_port") == config.listen_port
                    and status.get("upstream_url") == config.upstream_url
                    and status.get("state") in ("healthy", "recovering")
                ):
                    break
            except (httpx.HTTPError, OSError, ValueError):
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError(
                "Collector service failed its authenticated readiness check"
            )
    print(f"Installed collector service: {path}")
    return 0


def _cmd_uninstall_service(args: argparse.Namespace) -> int:
    config = load_config(args.data_dir)
    removed = uninstall_service(config, dry_run=args.dry_run)
    if removed:
        print(f"Removed collector service: {removed}")
    else:
        print("No collector service definition found.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level Metis CLI argument parser."""
    parser = argparse.ArgumentParser(prog="metis", description="Metis CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collector_parser = subparsers.add_parser(
        "collector", help="Manage the local OTLP collector"
    )
    col_sub = collector_parser.add_subparsers(dest="collector_command", required=True)

    p_init = col_sub.add_parser("init", help="Initialize collector config and secrets")
    p_init.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_init.add_argument("--upstream-url", default="http://localhost:8000")
    p_init.add_argument("--mode", choices=("local", "gateway"), default="local")
    p_init.add_argument("--listen-host", default="127.0.0.1")
    p_init.add_argument("--listen-port", type=int, default=4318)
    p_init.add_argument("--allow-non-loopback", action="store_true")
    p_init.add_argument("--developer-identifier", default=None)
    p_init.add_argument("--use-os-keyring", action="store_true")
    p_init.add_argument("--force", action="store_true")
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=_cmd_init)

    p_run = col_sub.add_parser("run", help="Run the collector daemon in the foreground")
    p_run.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_run.add_argument("--log-level", default="info")
    p_run.set_defaults(func=_cmd_run)

    p_status = col_sub.add_parser("status", help="Show collector and queue status")
    p_status.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=_cmd_status)

    p_pause = col_sub.add_parser("pause", help="Pause upstream forwarding")
    p_pause.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_pause.add_argument("--json", action="store_true")
    p_pause.set_defaults(func=_cmd_pause)

    p_resume = col_sub.add_parser("resume", help="Resume upstream forwarding")
    p_resume.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_resume.add_argument(
        "--update-key",
        action="store_true",
        help="Read replacement ingest key from METIS_KEY env or interactive prompt",
    )
    p_resume.add_argument("--json", action="store_true")
    p_resume.set_defaults(func=_cmd_resume)

    p_flush = col_sub.add_parser("flush", help="Flush queued telemetry immediately")
    p_flush.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_flush.add_argument("--timeout", type=float, default=15.0)
    p_flush.add_argument("--json", action="store_true")
    p_flush.set_defaults(func=_cmd_flush)

    p_diag = col_sub.add_parser(
        "diagnostics", help="Show detailed collector diagnostics"
    )
    p_diag.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_diag.add_argument("--json", action="store_true")
    p_diag.set_defaults(func=_cmd_diagnostics)

    p_inst = col_sub.add_parser("install-service", help="Install OS background service")
    p_inst.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_inst.add_argument("--dry-run", action="store_true")
    p_inst.set_defaults(func=_cmd_install_service)

    p_uninst = col_sub.add_parser(
        "uninstall-service", help="Uninstall OS background service"
    )
    p_uninst.add_argument("--data-dir", type=Path, default=_default_data_dir())
    p_uninst.add_argument("--dry-run", action="store_true")
    p_uninst.set_defaults(func=_cmd_uninstall_service)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `metis`."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, RuntimeError, OSError, httpx.HTTPError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
