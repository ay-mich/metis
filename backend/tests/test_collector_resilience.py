from __future__ import annotations

import gzip
import json
import logging
import os
import random
import stat
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.resource.v1.resource_pb2 import Resource

from metis.cli import main as cli_main
from metis.collector.config import CollectorConfig, init_collector_dir
from metis.collector.forwarder import CollectorForwarder, CollectorHeartbeatRequest
from metis.collector.sanitizer import SanitizedBatch
from metis.collector.server import create_collector_app
from metis.collector.service import (
    install_service,
    render_launchd_plist,
    render_systemd_unit,
    render_windows_task_script,
    uninstall_service,
)
from metis.collector.storage import EncryptedDiskQueue
from metis.ingest.router import CollectorHeartbeatRequest as ServerHeartbeatRequest


class FakeClock:
    def __init__(self, start: float = 10_000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _batch(signal: str = "logs", events: int = 2, tag: bytes = b"b") -> SanitizedBatch:
    return SanitizedBatch(
        signal=signal,  # type: ignore[arg-type]
        payload_gzip=gzip.compress(tag, compresslevel=1),
        event_count=events,
        dropped_records=0,
        oldest_event_ts=9_999.0,
    )


def _otlp_log_bytes(prompt_secret: str = "TOP_SECRET_PROMPT") -> bytes:
    av = lambda s: AnyValue(string_value=s)
    req = ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(
                    attributes=[KeyValue(key="service.name", value=av("claude-code"))]
                ),
                scope_logs=[
                    ScopeLogs(
                        log_records=[
                            LogRecord(
                                time_unix_nano=1_700_000_000_000_000_000,
                                body=av(prompt_secret),
                                attributes=[
                                    KeyValue(
                                        key="event.name",
                                        value=av("claude_code.api_request"),
                                    ),
                                    KeyValue(
                                        key="model", value=av("claude-sonnet-4-5")
                                    ),
                                    KeyValue(key="prompt", value=av(prompt_secret)),
                                ],
                            )
                        ]
                    )
                ],
            )
        ]
    )
    return req.SerializeToString()


@pytest.mark.asyncio
async def test_forwarder_outage_degraded_recovery_priority_and_heartbeat(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    clock = FakeClock()
    cfg = CollectorConfig(
        collector_id="col-test-resilience",
        upstream_url="https://metis.example.com",
        data_dir=tmp_path,
        degraded_failure_threshold=2,
        initial_retry_delay_sec=2.0,
        max_retry_delay_sec=10.0,
        degraded_probe_interval_sec=15.0,
        offline_log_interval_sec=30.0,
        recovery_jitter_max_sec=3.0,
        replay_max_batches_per_sec=2.0,
    )
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    ingest_key = "mt_live_" + "test" * 6

    upstream_up = False
    delivered: list[tuple[str, str, bytes]] = []
    heartbeats: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {ingest_key}"
        assert request.headers["X-Metis-Collector-Id"] == cfg.collector_id
        if request.url.path == "/v1/collectors/heartbeat":
            heartbeats.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        if not upstream_up:
            return httpx.Response(503, headers={"Retry-After": "4"})
        delivered.append(
            (
                request.url.path,
                request.headers["X-Metis-Traffic-Class"],
                request.content,
            )
        )
        return httpx.Response(200, content=b"")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fwd = CollectorForwarder(
            cfg,
            queue,
            ingest_key,
            http_client=client,
            clock=clock,
            sleep_fn=clock.sleep,
            rng=random.Random(1),
        )
        fwd.ingest_batch(_batch(events=3, tag=b"first-outage"))

        # Failure 1 -> retrying
        await fwd.step_once()
        assert fwd.state == "retrying"

        # Wait past Retry-After=4 -> Failure 2 -> degraded
        clock.now += 5.0
        await fwd.step_once()
        assert fwd.state == "degraded"
        assert (
            sum(
                1
                for r in caplog.records
                if "Metis unavailable. Buffering locally." in r.message
            )
            == 1
        )

        # Enqueue another batch while degraded -> buffered as replay (priority=1)
        fwd.ingest_batch(_batch(events=4, tag=b"second-outage"))

        # Advance past offline_log_interval_sec -> rate-limited offline summary
        clock.now += 31.0
        await fwd.step_once()
        assert any(
            "Offline for" in r.message and "7 events queued." in r.message
            for r in caplog.records
        )

        # Heartbeat while degraded posts CollectorHeartbeatRequest contract
        assert await fwd.send_heartbeat_once() is True
        hb = CollectorHeartbeatRequest.model_validate(heartbeats[-1])
        server_hb = ServerHeartbeatRequest.model_validate(heartbeats[-1])
        assert hb.collector_id == cfg.collector_id
        assert server_hb.collector_id == cfg.collector_id
        assert hb.status == "degraded"
        assert hb.pending_events == 7

        # Upstream recovers; probe succeeds, jitter applied, live item prioritized ahead of replay
        upstream_up = True
        clock.now += 20.0
        await fwd.step_once()
        assert fwd.state == "recovering"
        assert any(
            "Connection restored. Replaying backlog." in r.message
            for r in caplog.records
        )
        assert clock() < fwd._next_replay_at <= clock() + 3.0

        # Ingest a live batch during recovery -> priority=0 -> delivered before remaining replay!
        fwd.ingest_batch(_batch(events=2, tag=b"live-during-recovery"))
        await fwd.step_once()
        clock.now += 3
        await fwd.step_once()
        assert fwd.state == "healthy"
        assert any(
            "Recovery complete. 9 events delivered." in r.message
            for r in caplog.records
        )

        assert [item[1] for item in delivered] == ["replay", "live", "replay"]
        assert gzip.decompress(delivered[1][2]) == b"live-during-recovery"
    queue.close()


@pytest.mark.asyncio
async def test_forwarder_auth_error_401_403_and_400_handling(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    clock = FakeClock()
    cfg = CollectorConfig(upstream_url="https://metis.example.com", data_dir=tmp_path)
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    bad_key = "mt_live_" + "revoked" * 3
    good_key = "mt_live_" + "fresh" * 4

    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers["Authorization"]
        attempts.append(f"{request.url.path}:{auth}")
        if request.url.path == "/v1/metrics":
            return httpx.Response(400)
        if request.url.path == "/v1/agent-config" and auth == f"Bearer {good_key}":
            return httpx.Response(
                200, json={"workspace_id": "00000000-0000-0000-0000-000000000001"}
            )
        if auth != f"Bearer {good_key}":
            return httpx.Response(401)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fwd = CollectorForwarder(
            cfg, queue, bad_key, http_client=client, clock=clock, sleep_fn=clock.sleep
        )
        # 400 drops invalid batch without triggering auth_error or degraded
        fwd.ingest_batch(_batch(signal="metrics", events=2, tag=b"bad-schema"))
        await fwd.step_once()
        assert fwd.state == "healthy"
        assert queue.stats(now=clock()).total_dropped_events == 2

        # 401 suspends delivery & heartbeats and logs prefix (never full key)
        fwd.ingest_batch(_batch(signal="logs", events=5, tag=b"needs-good-key"))
        await fwd.step_once()
        assert fwd.state == "auth_error"
        assert await fwd.send_heartbeat_once() is False
        assert await fwd.step_once() is False

        log_text = "\n".join(r.message for r in caplog.records)
        assert "mt_live_revo..." in log_text
        assert "metis collector resume" in log_text
        assert bad_key not in log_text

        # A revoked credential cannot establish origin after the fact.
        with pytest.raises(ValueError):
            await fwd.resume(new_ingest_key=good_key)
        queue.workspace("00000000-0000-0000-0000-000000000001")
        await fwd.resume(new_ingest_key=good_key)
        await fwd.step_once()
        assert fwd.state == "healthy"
        assert queue.stats(now=clock()).total_delivered_events == 5
    queue.close()


def test_collector_server_endpoints_agent_config_cache_and_control_auth(
    tmp_path: Path,
) -> None:
    cfg, control_token = init_collector_dir(
        tmp_path,
        upstream_url="https://metis.example.com",
        ingest_key="mt_live_server_key_123456",
    )
    upstream_state = {"up": True, "received_logs": 0}

    def upstream_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/agent-config":
            if not upstream_state["up"]:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "enabled_agents": ["claude_code"],
                    "privacy_mode": "privacy_first",
                },
            )
        if request.url.path == "/v1/logs":
            if not upstream_state["up"]:
                return httpx.Response(503)
            upstream_state["received_logs"] += 1
            return httpx.Response(200)
        return httpx.Response(200)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(upstream_handler))
    app = create_collector_app(
        cfg,
        ingest_key="mt_live_server_key_123456",
        control_token=control_token,
        http_client=mock_client,
    )

    with TestClient(app) as client:
        # OTLP ingest accepts protobuf and returns empty protobuf 200 OK
        resp = client.post(
            "/v1/logs",
            content=_otlp_log_bytes("SECRET_PROMPT_AT_HTTP_EDGE"),
            headers={"Content-Type": "application/x-protobuf"},
        )
        assert resp.status_code == 200
        assert resp.content == b""

        # Invalid media type / malformed JSON rejected cleanly
        assert (
            client.post(
                "/v1/logs", content=b"{}", headers={"Content-Type": "text/plain"}
            ).status_code
            == 415
        )
        assert (
            client.post(
                "/v1/logs",
                content=b"{bad",
                headers={"Content-Type": "application/json"},
            ).status_code
            == 400
        )

        # agent-config fetches upstream and caches 0o600 file; serves cache on outage
        cfg_ok = client.get("/v1/agent-config")
        assert cfg_ok.status_code == 200
        assert cfg_ok.json()["enabled_agents"] == ["claude_code"]
        cache_file = tmp_path / "agent-config-cache.json"
        assert cache_file.exists()
        if os.name == "posix":
            assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600

        upstream_state["up"] = False
        cfg_cached = client.get("/v1/agent-config")
        assert cfg_cached.status_code == 200
        assert cfg_cached.headers.get("X-Metis-Config-Cache") == "stale"
        assert cfg_cached.json()["enabled_agents"] == ["claude_code"]

        # Health endpoint works without control token
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["collector_id"] == cfg.collector_id

        # Control API requires matching X-Metis-Control-Token
        assert client.get("/_metis/v1/status").status_code == 401
        assert (
            client.get(
                "/_metis/v1/status", headers={"X-Metis-Control-Token": "wrong"}
            ).status_code
            == 401
        )

        auth_hdr = {"X-Metis-Control-Token": control_token}
        assert client.get("/_metis/v1/status", headers=auth_hdr).status_code == 200
        assert (
            client.post("/_metis/v1/pause", headers=auth_hdr).json()["state"]
            == "paused"
        )
        assert client.post("/_metis/v1/resume", headers=auth_hdr, json={}).json()[
            "state"
        ] in ("healthy", "recovering")

        upstream_state["up"] = True
        flush_res = client.post(
            "/_metis/v1/flush", headers=auth_hdr, json={"timeout_sec": 5.0}
        )
        assert flush_res.status_code == 200
        assert flush_res.json()["flushed"] is True
        assert upstream_state["received_logs"] >= 1

        diag = client.get("/_metis/v1/diagnostics", headers=auth_hdr)
        assert diag.status_code == 200
        assert diag.json()["storage"]["agent_config_cached"] is True


def test_service_renderers_and_dry_run_install(tmp_path: Path) -> None:
    cfg = CollectorConfig(data_dir=tmp_path / "col", collector_id="col-svc")
    plist = render_launchd_plist(cfg, executable="/usr/local/bin/metis")
    unit = render_systemd_unit(cfg, executable="/usr/local/bin/metis")
    ps1 = render_windows_task_script(cfg, executable="C:\\metis\\metis.exe")

    assert "dev.metis.collector" in plist
    assert "ExecStart=/usr/local/bin/metis collector run" in unit
    assert "Register-ScheduledTask" in ps1
    for rendered in (plist, unit, ps1):
        assert "ingest.key" not in rendered
        assert "control.token" not in rendered

    mac_path = install_service(
        cfg, platform_name="darwin", home_dir=tmp_path, dry_run=True
    )
    assert mac_path.exists()
    assert (
        uninstall_service(cfg, platform_name="darwin", home_dir=tmp_path, dry_run=True)
        == mac_path
    )
    assert not mac_path.exists()

    lin_path = install_service(
        cfg, platform_name="linux", home_dir=tmp_path, dry_run=True
    )
    assert lin_path.exists()
    assert (
        uninstall_service(cfg, platform_name="linux", home_dir=tmp_path, dry_run=True)
        == lin_path
    )


def test_cli_init_never_accepts_key_flag_and_offline_status_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir = tmp_path / "cli_col"
    secret_key = "mt_live_" + "cli" * 6
    monkeypatch.setenv("METIS_KEY", secret_key)

    # Reject raw key as a CLI flag.
    with pytest.raises(SystemExit):
        cli_main(
            [
                "collector",
                "init",
                "--data-dir",
                str(data_dir),
                "--ingest-key",
                secret_key,
            ]
        )

    rc = cli_main(
        [
            "collector",
            "init",
            "--data-dir",
            str(data_dir),
            "--upstream-url",
            "https://metis.example.com",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["key_configured"] is True
    assert secret_key not in json.dumps(out)

    # Offline fallback when daemon is stopped.
    assert cli_main(["collector", "status", "--data-dir", str(data_dir), "--json"]) == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["daemon_running"] is False
    assert status_out["state"] == "stopped"
    assert secret_key not in json.dumps(status_out)

    assert (
        cli_main(["collector", "diagnostics", "--data-dir", str(data_dir), "--json"])
        == 0
    )
    diag_out = json.loads(capsys.readouterr().out)
    assert diag_out["daemon_running"] is False
    assert diag_out["config"]["data_dir"] == str(data_dir)


@pytest.mark.asyncio
async def test_restart_quarantine_pacing_and_key_rotation(tmp_path: Path) -> None:
    clock = FakeClock()
    cfg, _ = init_collector_dir(tmp_path, ingest_key="first")
    again, _ = init_collector_dir(tmp_path, ingest_key="first", force=True)
    assert cfg.collector_id == again.collector_id
    with pytest.raises(ValueError):
        init_collector_dir(tmp_path, upstream_url="https://other.invalid", force=True)
    with pytest.raises(ValueError):
        init_collector_dir(tmp_path, ingest_key="other", force=True)

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/agent-config":
            return httpx.Response(
                200, json={"workspace_id": "00000000-0000-0000-0000-000000000002"}
            )
        seen.append(request.headers["X-Metis-Traffic-Class"])
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "20"})
        return httpx.Response(200)

    key = os.urandom(32)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        queue = EncryptedDiskQueue(tmp_path, key)
        first = CollectorForwarder(cfg, queue, "first", http_client=client, clock=clock)
        queue.workspace("00000000-0000-0000-0000-000000000001")
        first.ingest_batch(_batch())
        first.ingest_batch(_batch())
        queue.close()
        queue = EncryptedDiskQueue(tmp_path, key)
        with pytest.raises(ValueError, match="destination"):
            CollectorForwarder(cfg, queue, "other", http_client=client, clock=clock)
        cfg.recovery_jitter_max_sec = 0
        resumed = CollectorForwarder(
            cfg, queue, "first", http_client=client, clock=clock
        )
        assert resumed.state == "recovering"
        with pytest.raises(ValueError, match="another workspace"):
            await resumed.resume("other")
        assert not seen
        await resumed.step_once()
        assert not await resumed.step_once()
        resumed.ingest_batch(_batch())
        await resumed.step_once()
        assert seen == ["replay", "live"]
        clock.now += 22
        assert await resumed.step_once()
        assert not await resumed.step_once()
        clock.now += 1
        assert await resumed.step_once()
        assert queue.stats(now=clock()).queued_batches == 0
        queue.close()


def test_expiry_on_lease_without_stats_or_new_writes(tmp_path: Path) -> None:
    queue = EncryptedDiskQueue(tmp_path, os.urandom(32))
    queue.enqueue(_batch(), now=100)
    assert queue.lease_next(now=100 + 7 * 86400) is None
    stats = queue.stats(now=100 + 7 * 86400)
    assert stats.queued_events == stats.queued_bytes == 0
    assert stats.total_dropped_events == 2
    queue.close()


@pytest.mark.asyncio
async def test_network_ingress_requires_credentials(tmp_path: Path) -> None:
    cfg = CollectorConfig(
        data_dir=tmp_path, listen_host="0.0.0.0", allow_non_loopback=True
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200))
    ) as upstream:
        app = create_collector_app(
            cfg, ingest_key="synthetic", control_token="control", http_client=upstream
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            for signal in ("logs", "metrics", "traces"):
                assert (await client.post("/v1/" + signal)).status_code == 401
            assert (await client.get("/v1/agent-config")).status_code == 401
            assert (
                await client.post(
                    "/v1/logs", headers={"Authorization": "Bearer synthetic"}
                )
            ).status_code == 200
        app.state.collector_storage.close()


def test_service_readiness_rejects_stale_daemon(tmp_path, monkeypatch):
    from metis import cli

    cfg, _ = init_collector_dir(tmp_path, ingest_key="synthetic")
    monkeypatch.setattr(cli, "install_service", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    status = {
        "daemon_running": True,
        "collector_id": "stale",
        "listen_port": cfg.listen_port,
        "upstream_url": cfg.upstream_url,
        "state": "healthy",
    }
    monkeypatch.setattr(cli, "_control_request", lambda *args, **kwargs: status)
    args = ["collector", "install-service", "--data-dir", str(tmp_path)]
    assert cli_main(args) == 1
    status["collector_id"] = cfg.collector_id
    assert cli_main(args) == 0
