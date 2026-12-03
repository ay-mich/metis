from __future__ import annotations

from metis.ingest.providers import PROVIDER_SPECS, run_provider_test_scenario


def test_all_eight_providers_defined_with_signals_and_views() -> None:
    expected = {
        "claude_code",
        "codex",
        "gemini_cli",
        "openrouter",
        "github_copilot",
        "opencode",
        "cursor",
        "cline",
    }
    assert set(PROVIDER_SPECS.keys()) == expected
    for pid, spec in PROVIDER_SPECS.items():
        assert spec["id"] == pid
        assert len(spec["signals"]) >= 4
        for sig in spec["signals"]:
            assert all(
                endpoint in ("/v1/logs", "/v1/metrics", "/v1/traces")
                for endpoint in (sig["endpoint"], *sig.get("additional_endpoints", ()))
            )
            assert len(sig["metis_views"]) >= 1


def test_dry_run_test_scenario_passes_and_strips_canaries_for_every_provider() -> None:
    for pid in PROVIDER_SPECS:
        res = run_provider_test_scenario(pid)
        assert res["provider_id"] == pid
        assert res["passed"] is True
        assert res["privacy_verified"] is True
        assert res["parsed_count"] >= 1
        assert "METIS_PRIVACY_CANARY_SECRET_98765" not in repr(res["parsed_items"])
