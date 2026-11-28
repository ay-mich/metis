from __future__ import annotations

from datetime import date, timedelta

from metis.analytics.insights import (
    compute_adoption_insights,
    compute_cache_insights,
    compute_seat_insights,
    compute_spend_insights,
)


def test_spend_insights_forecast_anomaly_and_concentration() -> None:
    start = date(2026, 11, 1)
    # 14 steady days around $100 + 1 huge spike day at $350
    daily = []
    for i in range(15):
        d = (start + timedelta(days=i)).isoformat()
        cost = 350.0 if i == 10 else 100.0 + i * 2.0
        daily.append(
            {
                "day": d,
                "cost_usd": cost,
                "input_tokens": 100_000,
                "output_tokens": 50_000,
                "cache_read_tokens": 500_000,
                "cache_creation_tokens": 50_000,
            }
        )

    payload = {
        "summary": {
            "total_cost_usd": sum(d["cost_usd"] for d in daily),
            "total_requests": 1000,
            "total_tokens": 10_000_000,
        },
        "daily": daily,
        "by_model": [
            {"model": "claude-opus-4", "requests": 150, "cost_usd": 1200.0, "total_tokens": 3_000_000},
            {"model": "claude-sonnet-4", "requests": 850, "cost_usd": 700.0, "total_tokens": 7_000_000},
        ],
        "by_team": [
            {"team_name": "Platform", "active_users": 5, "cost_usd": 1300.0, "total_tokens": 6_000_000},
            {"team_name": "Mobile", "active_users": 5, "cost_usd": 600.0, "total_tokens": 4_000_000},
        ],
        "top_users": [
            {"user_identifier": "u1@acme.dev", "display_name": "U1", "team_name": "Platform", "requests": 300, "cost_usd": 950.0},
            {"user_identifier": "u2@acme.dev", "display_name": "U2", "team_name": "Platform", "requests": 100, "cost_usd": 200.0},
            {"user_identifier": "u3@acme.dev", "display_name": "U3", "team_name": "Mobile", "requests": 100, "cost_usd": 180.0},
            {"user_identifier": "u4@acme.dev", "display_name": "U4", "team_name": "Mobile", "requests": 100, "cost_usd": 170.0},
            {"user_identifier": "u5@acme.dev", "display_name": "U5", "team_name": "Mobile", "requests": 100, "cost_usd": 150.0},
        ],
    }

    res = compute_spend_insights(payload, days=15)
    assert len(res["forecast"]) == 7
    assert res["metrics"]["projected_30d_cost_usd"] > 0
    assert res["metrics"]["anomaly_count"] == 1
    assert res["anomalies"][0]["day"] == (start + timedelta(days=10)).isoformat()
    assert res["metrics"]["outlier_user_count"] == 1
    assert any(h["id"] == "spend_forecast" for h in res["highlights"])
    assert any(h["id"] == "spend_anomaly" for h in res["highlights"])
    assert any(h["id"] == "model_cost_skew" for h in res["highlights"])


def test_seat_insights_stickiness_tiers_and_team_dormancy() -> None:
    payload = {
        "summary": {
            "licensed_seats": 10,
            "active_7d": 5,
            "active_30d": 7,
            "dormant_seats": 3,
            "utilization_pct": 70.0,
            "reclaimable_monthly_usd": 90.0,
        },
        "seats": [
            {"team_name": "Platform", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 300},
            {"team_name": "Platform", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 120},
            {"team_name": "Platform", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 100},
            {"team_name": "Platform", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 100},
            {"team_name": "Platform", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 100},
            {"team_name": "Mobile", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 80},
            {"team_name": "Mobile", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "active", "requests": 10},
            {"team_name": "Mobile", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "dormant", "requests": 0},
            {"team_name": "Mobile", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "dormant", "requests": 0},
            {"team_name": "Mobile", "is_licensed": True, "monthly_seat_cost": 30.0, "status": "dormant", "requests": 0},
        ],
    }

    res = compute_seat_insights(payload, days=30)
    m = res["metrics"]
    assert m["stickiness_pct"] == round((5 / 7) * 100.0, 1)
    assert m["annual_reclaimable_usd"] == 1080.0
    assert m["nominal_seat_cost_usd"] == 30.0
    assert m["effective_seat_cost_usd"] == round(300.0 / 7, 2)
    assert m["tiers"]["power"] == 1
    assert m["tiers"]["light"] == 1
    assert m["tiers"]["dormant"] == 3
    assert m["by_team_utilization"][0]["team_name"] == "Mobile"
    assert m["by_team_utilization"][0]["utilization_pct"] == 40.0


def test_cache_insights_multiplier_upside_and_drop_anomaly() -> None:
    start = date(2026, 11, 1)
    daily = [
        {
            "day": (start + timedelta(days=i)).isoformat(),
            "cache_hit_ratio_pct": 35.0 if i == 6 else 80.0,
            "cache_read_tokens": 100_000,
        }
        for i in range(10)
    ]
    payload = {
        "summary": {
            "cache_hit_ratio_pct": 75.0,
            "estimated_savings_usd": 270.0,
            "cache_read_tokens": 100_000_000,
            "cache_creation_tokens": 20_000_000,
            "uncached_input_tokens": 13_333_333,
        },
        "daily": daily,
        "by_user": [
            {
                "user_identifier": "low@acme.dev",
                "display_name": "Low",
                "team_name": "Core",
                "cache_hit_ratio_pct": 30.0,
                "estimated_savings_usd": 10.0,
                "cache_read_tokens": 3_000_000,
                "total_prompt_tokens": 10_000_000,
            },
            {
                "user_identifier": "high@acme.dev",
                "display_name": "High",
                "team_name": "Core",
                "cache_hit_ratio_pct": 85.0,
                "estimated_savings_usd": 260.0,
                "cache_read_tokens": 97_000_000,
                "total_prompt_tokens": 114_000_000,
            },
        ],
    }

    res = compute_cache_insights(payload, days=30)
    assert res["metrics"]["reuse_multiplier"] == 5.0
    assert res["metrics"]["low_cache_user_count"] == 1
    assert res["metrics"]["potential_extra_savings_usd"] > 0
    assert res["metrics"]["anomaly_count"] == 1
    assert res["anomalies"][0]["day"] == (start + timedelta(days=6)).isoformat()


def test_adoption_insights_momentum_errors_and_tool_friction() -> None:
    payload = {
        "weekly": [
            {"week_start": "2026-10-19", "wau": 20, "sessions": 80, "sessions_per_user": 4.0, "active_hours": 50.0, "requests": 400, "errors": 4, "error_rate_pct": 1.0},
            {"week_start": "2026-10-26", "wau": 25, "sessions": 100, "sessions_per_user": 4.0, "active_hours": 75.0, "requests": 500, "errors": 5, "error_rate_pct": 1.0},
            {"week_start": "2026-11-02", "wau": 30, "sessions": 120, "sessions_per_user": 4.0, "active_hours": 90.0, "requests": 600, "errors": 6, "error_rate_pct": 1.0},
            {"week_start": "2026-11-09", "wau": 35, "sessions": 150, "sessions_per_user": 4.3, "active_hours": 140.0, "requests": 700, "errors": 50, "error_rate_pct": 6.67},
        ],
        "surfaces": [
            {"surface": "cli", "users": 25, "requests": 1500},
            {"surface": "desktop", "users": 10, "requests": 500},
        ],
        "top_tools": [
            {"tool_name": "Bash", "calls": 100, "accepted": 60, "rejected": 40, "accept_rate_pct": 60.0, "avg_duration_ms": 400},
            {"tool_name": "Read", "calls": 200, "accepted": 196, "rejected": 4, "accept_rate_pct": 98.0, "avg_duration_ms": 50},
        ],
        "errors": [{"error_type": "rate_limit", "count": 45}],
    }

    res = compute_adoption_insights(payload)
    assert res["metrics"]["projected_next_wau"] == 40
    assert res["metrics"]["wau_4w_change_pct"] == 75.0
    assert res["metrics"]["hours_per_active_user"] == 4.0
    assert res["metrics"]["anomaly_count"] == 1
    assert any(h["id"] == "tool_friction" for h in res["highlights"])
    assert any(h["id"] == "error_spike" for h in res["highlights"])


def test_insights_handle_empty_and_zero_denominators_cleanly() -> None:
    empty_spend = compute_spend_insights(
        {"summary": {"total_cost_usd": 0, "total_requests": 0}, "daily": [], "by_model": [], "by_team": [], "top_users": []},
        days=30,
    )
    assert empty_spend["metrics"]["projected_30d_cost_usd"] == 0.0
    assert empty_spend["forecast"] == []

    empty_seats = compute_seat_insights(
        {"summary": {"licensed_seats": 0, "active_7d": 0, "active_30d": 0, "dormant_seats": 0, "utilization_pct": 0.0, "reclaimable_monthly_usd": 0.0}, "seats": []},
        days=30,
    )
    assert empty_seats["metrics"]["stickiness_pct"] == 0.0

    empty_cache = compute_cache_insights(
        {"summary": {"cache_hit_ratio_pct": 0.0, "estimated_savings_usd": 0.0, "cache_read_tokens": 0, "cache_creation_tokens": 0, "uncached_input_tokens": 0}, "daily": [], "by_user": []},
        days=30,
    )
    assert empty_cache["metrics"]["reuse_multiplier"] == 0.0

    empty_adoption = compute_adoption_insights({"weekly": [], "surfaces": [], "top_tools": [], "errors": []})
    assert empty_adoption["metrics"]["projected_next_wau"] == 0
