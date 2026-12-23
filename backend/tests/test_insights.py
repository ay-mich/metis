from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from metis.analytics.insights import (
    compute_adoption_insights,
    compute_cache_insights,
    compute_seat_insights,
    compute_spend_insights,
)
from metis.analytics.repository import _resolve_date_window, cost_coverage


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

    res = compute_seat_insights(payload)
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
                "cache_upside_usd": 12.0,
                "cache_read_tokens": 3_000_000,
                "total_prompt_tokens": 10_000_000,
            },
            {
                "user_identifier": "high@acme.dev",
                "display_name": "High",
                "team_name": "Core",
                "cache_hit_ratio_pct": 85.0,
                "estimated_savings_usd": 260.0,
                "cache_upside_usd": 0.0,
                "cache_read_tokens": 97_000_000,
                "total_prompt_tokens": 114_000_000,
            },
        ],
    }

    res = compute_cache_insights(payload, days=30, total_cache_upside_usd=12.0)
    assert res["metrics"]["reuse_multiplier"] == 5.0
    assert res["metrics"]["low_cache_user_count"] == 1
    assert res["metrics"]["potential_extra_savings_usd"] == 12.0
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
    assert res["metrics"]["wau_4w_change_pct"] is None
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
    )
    assert empty_seats["metrics"]["stickiness_pct"] == 0.0

    empty_cache = compute_cache_insights(
        {"summary": {"cache_hit_ratio_pct": 0.0, "estimated_savings_usd": 0.0, "cache_read_tokens": 0, "cache_creation_tokens": 0, "uncached_input_tokens": 0}, "daily": [], "by_user": []},
        days=30,
    )
    assert empty_cache["metrics"]["reuse_multiplier"] == 0.0

    empty_adoption = compute_adoption_insights({"weekly": [], "surfaces": [], "top_tools": [], "errors": []})
    assert empty_adoption["metrics"]["projected_next_wau"] == 0


def test_partial_weeks_do_not_drive_adoption_forecasts() -> None:
    weeks = [
        {"week_start": "2026-11-01", "wau": 40, "sessions_per_user": 2, "active_hours": 80,
         "error_rate_pct": 0, "is_complete": True},
        {"week_start": "2026-11-08", "wau": 42, "sessions_per_user": 2, "active_hours": 84,
         "error_rate_pct": 0, "is_complete": True},
        {"week_start": "2026-11-15", "wau": 9, "sessions_per_user": 1, "active_hours": 9,
         "error_rate_pct": 0, "is_complete": False},
    ]
    result = compute_adoption_insights({"weekly": weeks})
    assert result["metrics"]["projected_next_wau"] == 0
    assert "partial week" in result["highlights"][0]["detail"]
    assert "WoW" not in result["highlights"][0]["detail"]


def test_cache_insights_respect_the_workspace_target() -> None:
    result = compute_cache_insights(
        {
            "summary": {
                "cache_hit_ratio_pct": 65, "cache_read_tokens": 650_000,
                "uncached_input_tokens": 350_000, "estimated_savings_usd": 1.95,
            },
            "by_user": [{"cache_hit_ratio_pct": 65, "total_prompt_tokens": 1_000_000,
                         "cache_read_tokens": 650_000, "cache_upside_usd": 0.0}],
        },
        days=7,
        target_ratio=60,
        total_cache_upside_usd=0.0,
    )
    assert result["metrics"]["target_hit_ratio_pct"] == 60
    assert result["metrics"]["potential_extra_savings_usd"] == 0
    assert result["metrics"]["potential_extra_savings_available"]


def test_spend_insights_returns_early_when_cost_coverage_is_below_threshold() -> None:
    res = compute_spend_insights(
        {
            "summary": {
                "total_cost_usd": 50.0,
                "total_requests": 100,
                "cost_coverage": {"reported": 8, "estimated": 2, "historical": 0, "unavailable": 90},
            },
            "daily": [
                {"day": "2026-11-26", "cost_usd": 25.0},
                {"day": "2026-11-27", "cost_usd": 25.0},
            ],
            "by_model": [{"model": "claude-opus-4", "requests": 10, "cost_usd": 50.0}],
            "by_team": [],
            "top_users": [],
        },
        days=7,
    )
    assert res["headline"] == "Cost unavailable for 90 of 100 requests."
    assert res["forecast"] == []
    assert res["anomalies"] == []
    assert res["metrics"]["projected_30d_cost_usd"] == 0.0
    assert res["metrics"]["trend_pct"] is None
    assert len(res["highlights"]) == 1
    assert res["highlights"][0]["id"] == "spend_cost_coverage"
    assert res["highlights"][0]["metric"] == "10 of 100 classified"


def test_spend_insights_computes_insights_with_minor_unpriced_gaps() -> None:
    start = date(2026, 11, 1)
    daily = [
        {"day": (start + timedelta(days=i)).isoformat(), "cost_usd": 100.0 + i * 2.0}
        for i in range(10)
    ]
    payload = {
        "summary": {
            "total_cost_usd": sum(d["cost_usd"] for d in daily),
            "total_requests": 1000,
            "cost_coverage": {"reported": 900, "estimated": 90, "historical": 0, "unavailable": 10},
        },
        "daily": daily,
        "by_model": [
            {"model": "claude-opus-4", "requests": 150, "cost_usd": 700.0},
            {"model": "claude-sonnet-4", "requests": 850, "cost_usd": 390.0},
        ],
        "by_team": [],
        "top_users": [
            {"user_identifier": f"u{i}@acme.dev", "cost_usd": 450.0 if i == 0 else 160.0}
            for i in range(5)
        ],
    }
    res = compute_spend_insights(payload, days=10)
    assert len(res["forecast"]) == 7
    assert res["metrics"]["projected_30d_cost_usd"] > 0
    assert "990 of 1,000 requests priced" in res["headline"]
    ids = {h["id"] for h in res["highlights"]}
    assert "spend_cost_coverage" in ids
    assert "spend_forecast" in ids
    assert "model_cost_skew" in ids
    assert "spend_concentration" in ids
    coverage_card = next(h for h in res["highlights"] if h["id"] == "spend_cost_coverage")
    assert coverage_card["severity"] == "warning"
    assert coverage_card["metric"] == "990 of 1,000 classified"

    # Exactly 80% boundary also computes insights while warning
    res_80 = compute_spend_insights(
        {
            **payload,
            "summary": {
                **payload["summary"],
                "total_requests": 100,
                "cost_coverage": {"reported": 70, "estimated": 10, "historical": 0, "unavailable": 20},
            },
        },
        days=10,
    )
    assert len(res_80["forecast"]) == 7
    assert any(h["id"] == "spend_cost_coverage" for h in res_80["highlights"])


def test_spend_insights_detects_drop_anomalies_and_weekday_baselines() -> None:
    # 14 days: weekdays ~$100/day, weekends ~$10/day, with one Tuesday drop to $5 (broken collector)
    start = date(2026, 11, 2)  # Monday
    daily = []
    drop_day = (start + timedelta(days=8)).isoformat()  # Second Tuesday
    for i in range(14):
        dt = start + timedelta(days=i)
        if dt.isoformat() == drop_day:
            cost = 5.0
        elif dt.weekday() >= 5:
            cost = 10.0
        else:
            cost = 100.0 + (i % 3) * 2.0
        daily.append({"day": dt.isoformat(), "cost_usd": cost})

    res = compute_spend_insights(
        {
            "summary": {"total_cost_usd": sum(d["cost_usd"] for d in daily), "total_requests": 500},
            "daily": daily,
            "by_model": [],
            "by_team": [],
            "top_users": [],
        },
        days=14,
    )
    assert res["metrics"]["anomaly_count"] == 1
    assert len(res["anomalies"]) == 1
    anom = res["anomalies"][0]
    assert anom["day"] == drop_day
    assert anom["direction"] == "drop"
    assert anom["delta_pct"] < -50.0
    assert anom["z_score"] <= -1.8
    assert "daily spend drop flagged" in res["headline"]
    drop_card = next(h for h in res["highlights"] if h["id"] == "spend_drop_anomaly")
    assert drop_card["kind"] == "anomaly"
    assert drop_card["severity"] == "warning"
    assert "below mean" in drop_card["detail"]


def test_spend_insights_handles_both_spikes_and_drops_and_ignores_trivial_or_unpriced_drops() -> None:
    start = date(2026, 11, 1)
    # 15 steady days at $100 with 1 spike ($320) and 1 drop ($5)
    daily = []
    for i in range(15):
        cost = 320.0 if i == 4 else (5.0 if i == 10 else 100.0)
        daily.append({"day": (start + timedelta(days=i)).isoformat(), "cost_usd": cost})
    res = compute_spend_insights(
        {
            "summary": {"total_cost_usd": sum(d["cost_usd"] for d in daily), "total_requests": 1000},
            "daily": daily,
            "by_model": [],
            "by_team": [],
            "top_users": [],
        },
        days=15,
    )
    directions = {a["day"]: a["direction"] for a in res["anomalies"]}
    assert directions[(start + timedelta(days=4)).isoformat()] == "spike"
    assert directions[(start + timedelta(days=10)).isoformat()] == "drop"
    assert "1 spend spike and 1 spend drop flagged" in res["headline"]
    ids = {h["id"] for h in res["highlights"]}
    assert {"spend_anomaly", "spend_drop_anomaly"}.issubset(ids)

    # Low baseline (< $5/day) should not trigger drop anomalies
    trivial_daily = [
        {"day": (start + timedelta(days=i)).isoformat(), "cost_usd": 0.0 if i == 5 else 1.5}
        for i in range(10)
    ]
    res_trivial = compute_spend_insights(
        {
            "summary": {"total_cost_usd": sum(d["cost_usd"] for d in trivial_daily), "total_requests": 50},
            "daily": trivial_daily,
            "by_model": [],
            "by_team": [],
            "top_users": [],
        },
        days=10,
    )
    assert res_trivial["anomalies"] == []

    # A day with $0 known spend because that day's requests were unpriced should not be flagged as a drop
    unpriced_day_daily = [
        {
            "day": (start + timedelta(days=i)).isoformat(),
            "cost_usd": 0.0 if i == 5 else 100.0,
            "cost_coverage": (
                {"reported": 0, "estimated": 0, "historical": 0, "subscription": 0, "unavailable": 10}
                if i == 5
                else {"reported": 100, "estimated": 0, "historical": 0, "subscription": 0, "unavailable": 0}
            ),
        }
        for i in range(10)
    ]
    res_unpriced_day = compute_spend_insights(
        {
            "summary": {
                "total_cost_usd": 900.0,
                "total_requests": 910,
                "cost_coverage": {"reported": 900, "estimated": 0, "historical": 0, "subscription": 0, "unavailable": 10},
            },
            "daily": unpriced_day_daily,
            "by_model": [],
            "by_team": [],
            "top_users": [],
        },
        days=10,
    )
    assert res_unpriced_day["anomalies"] == []


def test_cost_coverage_helper_calculates_and_clamps_unavailable() -> None:
    assert cost_coverage({
        "cost_requests": 10,
        "reported_cost_count": 6,
        "estimated_cost_count": 2,
        "historical_cost_count": 1,
        "subscription_cost_count": 1,
    }) == {"reported": 6, "estimated": 2, "historical": 1, "subscription": 1, "unavailable": 0}

    assert cost_coverage({}) == {"reported": 0, "estimated": 0, "historical": 0, "subscription": 0, "unavailable": 0}

    # Clamps negative unavailable to 0 if priced counts exceed cost_requests
    assert cost_coverage({
        "cost_requests": 5,
        "reported_cost_count": 4,
        "estimated_cost_count": 3,
        "historical_cost_count": 0,
    })["unavailable"] == 0


def test_resolve_date_window_handles_relative_custom_and_end_date_only(monkeypatch) -> None:
    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 28, 15, 30, tzinfo=tz or UTC)

    monkeypatch.setattr("metis.analytics.repository.datetime", _FixedDateTime)

    # Default relative window (7 calendar days inclusive: Nov 22..Nov 28)
    since_d, until_d, since_ts, until_ts, span = _resolve_date_window(7)
    assert (since_d, until_d, span) == (date(2026, 11, 22), date(2026, 11, 28), 7)
    assert since_ts == datetime(2026, 11, 22, 0, 0, tzinfo=UTC)
    assert until_ts == datetime(2026, 11, 29, 0, 0, tzinfo=UTC)

    # Defensive end_date without start_date
    since_d, until_d, since_ts, until_ts, span = _resolve_date_window(10, end_date=date(2026, 11, 20))
    assert (since_d, until_d, span) == (date(2026, 11, 11), date(2026, 11, 20), 10)
    assert since_ts == datetime(2026, 11, 11, 0, 0, tzinfo=UTC)
    assert until_ts == datetime(2026, 11, 21, 0, 0, tzinfo=UTC)

    # Custom range
    since_d, until_d, since_ts, until_ts, span = _resolve_date_window(
        30, start_date=date(2026, 11, 1), end_date=date(2026, 11, 5)
    )
    assert (since_d, until_d, span) == (date(2026, 11, 1), date(2026, 11, 5), 5)
    assert since_ts == datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    assert until_ts == datetime(2026, 11, 6, 0, 0, tzinfo=UTC)

    # start_date only uses today as until_day
    since_d, until_d, _, _, span = _resolve_date_window(30, start_date=date(2026, 11, 25))
    assert (since_d, until_d, span) == (date(2026, 11, 25), date(2026, 11, 28), 4)

    # OverflowError guard for extreme dates
    since_d, until_d, _, until_ts, _ = _resolve_date_window(
        30, start_date=date(9999, 12, 31), end_date=date(9999, 12, 31)
    )
    assert since_d == date(9999, 12, 31) and until_d == date(9999, 12, 31)
    assert until_ts == datetime.max.replace(tzinfo=UTC)


def test_spend_insights_uses_calendar_window_average_and_top50_median_label() -> None:
    # Weekday-only team: 20 active weekdays at $100/day in a 30-day calendar window ($2,000 total)
    start = date(2026, 11, 1)
    daily = [
        {"day": (start + timedelta(days=i)).isoformat(), "cost_usd": 100.0}
        for i in range(30)
        if (start + timedelta(days=i)).weekday() < 5
    ][:20]
    top_users = [
        {"user_identifier": f"u{i}@acme.dev", "cost_usd": 400.0 if i < 5 else 2.0}
        for i in range(50)
    ]
    res = compute_spend_insights(
        {
            "summary": {"total_cost_usd": 2000.0, "total_requests": 1000},
            "daily": daily,
            "by_model": [],
            "by_team": [],
            "top_users": top_users,
        },
        days=30,
    )
    assert res["metrics"]["avg_daily_cost_usd"] == round(2000.0 / 30, 2)
    assert res["metrics"]["projected_30d_cost_usd"] == 2000.0
    assert res["metrics"]["annualized_cost_usd"] == 24000.0
    conc = next(h for h in res["highlights"] if h["id"] == "spend_concentration")
    assert "top-50 median" in conc["detail"]
    assert "org median" not in conc["detail"]


def test_adoption_insights_prefers_complete_week_for_depth_and_checks_date_gaps() -> None:
    # Gap between 2026-10-12 and 2026-10-26 (14 days, missing a week), plus trailing partial week
    weeks = [
        {"week_start": "2026-10-05", "wau": 10, "sessions_per_user": 2.0, "active_hours": 20.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-10-12", "wau": 12, "sessions_per_user": 2.5, "active_hours": 30.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-10-26", "wau": 15, "sessions_per_user": 3.0, "active_hours": 45.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-11-02", "wau": 18, "sessions_per_user": 3.5, "active_hours": 72.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-11-09", "wau": 20, "sessions_per_user": 4.0, "active_hours": 100.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-11-16", "wau": 5, "sessions_per_user": 1.0, "active_hours": 5.0, "error_rate_pct": 0.0, "is_complete": False},
    ]
    res = compute_adoption_insights({"weekly": weeks})
    # Prefers complete_weeks[-1] (100h / 20 = 5.0h) instead of partial latest (5h / 5 = 1.0h)
    assert res["metrics"]["hours_per_active_user"] == 5.0
    # 2026-11-09 minus 2026-10-05 is 35 days (!= 28), so 4w change is None
    assert res["metrics"]["wau_4w_change_pct"] is None

    # Non-adjacent complete weeks (14-day gap) suppress WoW
    gapped = [
        {"week_start": "2026-11-02", "wau": 10, "sessions_per_user": 2.0, "active_hours": 20.0, "error_rate_pct": 0.0, "is_complete": True},
        {"week_start": "2026-11-16", "wau": 20, "sessions_per_user": 3.0, "active_hours": 60.0, "error_rate_pct": 0.0, "is_complete": True},
    ]
    res_gapped = compute_adoption_insights({"weekly": gapped})
    assert "WoW" not in res_gapped["highlights"][0]["detail"]
