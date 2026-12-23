"""Statistical insights, anomaly detection, forecasting, and calculated metrics.

Pure, deterministic computation over already-aggregated analytics responses so
every report view receives actionable explanations without extra SQL queries.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import median
from typing import Any


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stddev(values: list[float], avg: float) -> float:
    if len(values) < 2:
        return 0.0
    var = sum((v - avg) ** 2 for v in values) / len(values)
    return math.sqrt(var)


def _linear_regression(ys: list[float]) -> tuple[float, float]:
    """Return (slope, intercept) for y = slope * x + intercept over x = 0..n-1."""
    n = len(ys)
    if n < 2:
        return 0.0, (ys[0] if ys else 0.0)
    x_mean = (n - 1) / 2.0
    y_mean = sum(ys) / n
    num = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(ys))
    den = sum((i - x_mean) ** 2 for i in range(n))
    if den == 0:
        return 0.0, y_mean
    slope = num / den
    intercept = y_mean - slope * x_mean
    return slope, intercept


def _fmt_usd(amount: float) -> str:
    return f"USD {amount:,.2f}"


_MIN_PRICED_COVERAGE_RATIO = 0.80
_MIN_DROP_BASELINE_USD = 5.0
_SPEND_ANOMALY_Z_THRESHOLD = 1.8


def _day_has_sufficient_coverage(day_row: dict[str, Any], min_ratio: float) -> bool:
    """Return True unless a daily row's low cost is mostly explained by unpriced requests."""
    cov = day_row.get("cost_coverage")
    if not isinstance(cov, dict) or not cov:
        return True
    unavail = int(cov.get("unavailable", 0) or 0)
    if unavail <= 0:
        return True
    total = sum(int(v or 0) for v in cov.values())
    if total <= 0:
        return False
    return (total - unavail) / total >= min_ratio


def _scan_group_anomalies(items: list[tuple[dict[str, Any], float]]) -> list[dict[str, Any]]:
    """Detect spikes and drops within a homogeneous day group, re-checking if one side masks the other."""
    if len(items) < 5:
        return []

    def _find(
        subset: list[tuple[dict[str, Any], float]], *, want_spike: bool, want_drop: bool
    ) -> list[dict[str, Any]]:
        if len(subset) < 5:
            return []
        costs = [c for _, c in subset]
        avg = _mean(costs)
        std = _stddev(costs, avg)
        if std <= 0 or avg <= 0:
            return []
        found: list[dict[str, Any]] = []
        for d, cost in subset:
            z = (cost - avg) / std
            if want_spike and z >= _SPEND_ANOMALY_Z_THRESHOLD and cost >= avg * 1.25:
                found.append(
                    {
                        "day": d["day"],
                        "value": round(cost, 2),
                        "baseline": round(avg, 2),
                        "z_score": round(z, 2),
                        "direction": "spike",
                        "delta_pct": round(((cost - avg) / avg) * 100.0, 0),
                    }
                )
            elif (
                want_drop
                and z <= -_SPEND_ANOMALY_Z_THRESHOLD
                and avg >= _MIN_DROP_BASELINE_USD
                and cost <= avg * 0.75
                and _day_has_sufficient_coverage(d, _MIN_PRICED_COVERAGE_RATIO)
            ):
                found.append(
                    {
                        "day": d["day"],
                        "value": round(cost, 2),
                        "baseline": round(avg, 2),
                        "z_score": round(z, 2),
                        "direction": "drop",
                        "delta_pct": round(((cost - avg) / avg) * 100.0, 0),
                    }
                )
        return found

    first_pass = _find(items, want_spike=True, want_drop=True)
    spike_days = {a["day"] for a in first_pass if a["direction"] == "spike"}
    drop_days = {a["day"] for a in first_pass if a["direction"] == "drop"}

    # Re-check the opposite side without flagged outliers so an extreme spike cannot mask a drop (or vice versa).
    extra: list[dict[str, Any]] = []
    if spike_days and not drop_days:
        extra.extend(
            _find([(d, c) for d, c in items if d["day"] not in spike_days], want_spike=False, want_drop=True)
        )
    elif drop_days and not spike_days:
        extra.extend(
            _find([(d, c) for d, c in items if d["day"] not in drop_days], want_spike=True, want_drop=False)
        )

    combined = {a["day"]: a for a in [*first_pass, *extra]}
    return [combined[d["day"]] for d, _ in items if d["day"] in combined]


def _detect_spend_anomalies(
    daily: list[dict[str, Any]],
    daily_costs: list[float],
) -> list[dict[str, Any]]:
    """Detect daily spend spikes and drops using weekday/weekend-aware baselines when distinct."""
    if len(daily_costs) < 5:
        return []

    parsed_days: list[date | None] = []
    for d in daily:
        raw_day = d.get("day")
        try:
            parsed_days.append(date.fromisoformat(raw_day) if isinstance(raw_day, str) else None)
        except ValueError:
            parsed_days.append(None)

    weekday_items = [
        (d, c) for d, c, dt in zip(daily, daily_costs, parsed_days, strict=False) if dt is not None and dt.weekday() < 5
    ]
    weekend_items = [
        (d, c) for d, c, dt in zip(daily, daily_costs, parsed_days, strict=False) if dt is not None and dt.weekday() >= 5
    ]

    use_day_type_baselines = False
    if len(weekday_items) >= 5 and len(weekend_items) >= 2:
        wd_med = float(median(c for _, c in weekday_items))
        we_med = float(median(c for _, c in weekend_items))
        if wd_med > 0 and (we_med <= wd_med * 0.65 or we_med >= wd_med * 1.5):
            use_day_type_baselines = True

    if use_day_type_baselines:
        detected = {
            a["day"]: a
            for a in (*_scan_group_anomalies(weekday_items), *_scan_group_anomalies(weekend_items))
        }
        return [detected[d["day"]] for d in daily if d["day"] in detected]

    return _scan_group_anomalies(list(zip(daily, daily_costs, strict=False)))


def compute_spend_insights(data: dict[str, Any], days: int) -> dict[str, Any]:
    """Compute spend forecasts, daily anomalies, concentration, model efficiency, and user outliers."""
    summary = data.get("summary", {})
    daily = data.get("daily", [])
    by_model = data.get("by_model", [])
    by_team = data.get("by_team", [])
    top_users = data.get("top_users", [])

    total_cost = float(summary.get("total_cost_usd", 0.0) or 0.0)
    total_requests = int(summary.get("total_requests", 0) or 0)

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    forecast: list[dict[str, Any]] = []

    coverage = summary.get("cost_coverage", {})
    unavailable = int(coverage.get("unavailable", 0) or 0)
    priced = max(0, total_requests - unavailable)
    coverage_ratio = (priced / total_requests) if total_requests > 0 else (0.0 if unavailable > 0 else 1.0)
    coverage_pct = round(coverage_ratio * 100.0, 1)
    partial_coverage = unavailable > 0

    if partial_coverage and coverage_ratio < _MIN_PRICED_COVERAGE_RATIO:
        return {
            "headline": f"Cost unavailable for {unavailable:,} of {total_requests:,} requests.",
            "highlights": [{
                "id": "spend_cost_coverage",
                "kind": "benchmark",
                "severity": "warning",
                "title": "Incomplete cost coverage",
                "metric": f"{priced:,} of {total_requests:,} classified",
                "detail": (
                    f"Only {coverage_pct:.1f}% of recorded requests have pricing. "
                    "Forecasts and cost comparisons require at least 80% priced request coverage."
                ),
            }],
            "metrics": {
                "avg_daily_cost_usd": 0.0, "projected_30d_cost_usd": 0.0,
                "annualized_cost_usd": 0.0, "trend_pct": None, "median_user_cost_usd": 0.0,
                "top_share_pct": 0.0, "outlier_user_count": 0, "anomaly_count": 0,
            },
            "forecast": [],
            "anomalies": [],
        }

    if partial_coverage:
        highlights.append({
            "id": "spend_cost_coverage",
            "kind": "benchmark",
            "severity": "warning",
            "title": "Incomplete cost coverage",
            "metric": f"{priced:,} of {total_requests:,} classified",
            "detail": (
                f"Pricing covers {coverage_pct:.1f}% of requests ({unavailable:,} unpriced). "
                "Forecasts and breakdowns below reflect known spend only."
            ),
        })

    daily_costs = [float(d.get("cost_usd", 0.0) or 0.0) for d in daily]
    window_days = max(1, days)
    avg_daily_cost = total_cost / window_days
    active_avg_cost = _mean(daily_costs)
    std_daily_cost = _stddev(daily_costs, active_avg_cost)
    active_day_ratio = min(1.0, len(daily_costs) / window_days)

    # 1. Trend & 30-day forecast (blend of recent 7-day run rate and linear trend)
    slope, intercept = _linear_regression(daily_costs)
    recent_window = daily_costs[-7:] if len(daily_costs) >= 7 else daily_costs
    recent_avg = _mean(recent_window)

    trend_pct: float | None = None
    if len(daily_costs) >= 6:
        mid = len(daily_costs) // 2
        first_half = _mean(daily_costs[:mid])
        second_half = _mean(daily_costs[mid:])
        if first_half > 0:
            trend_pct = round(((second_half - first_half) / first_half) * 100.0, 1)

    if len(daily) >= 2 and total_cost > 0:
        last_day = date.fromisoformat(daily[-1]["day"])
        n = len(daily_costs)
        # Forecast next 7 days, damped so extreme slopes don't explode or go negative
        for step in range(1, 8):
            f_day = last_day + timedelta(days=step)
            lin_pred = intercept + slope * (n - 1 + step)
            blended = max(0.0, 0.55 * recent_avg + 0.45 * max(0.0, lin_pred))
            margin = max(std_daily_cost * 0.75, blended * 0.12)
            forecast.append(
                {
                    "day": f_day.isoformat(),
                    "projected_cost_usd": round(blended, 2),
                    "low_usd": round(max(0.0, blended - margin), 2),
                    "high_usd": round(blended + margin, 2),
                }
            )

        avg_forecast_daily = _mean([f["projected_cost_usd"] for f in forecast])
        projected_30d = round(avg_forecast_daily * active_day_ratio * 30.0, 2)
        annualized_usd = round(projected_30d * 12.0, 0)

        trend_note = (
            f"Trending {trend_pct:+.1f}% vs. the first half of the window."
            if trend_pct is not None
            else f"Based on a {window_days}-day average of {_fmt_usd(avg_daily_cost)}/day."
        )
        highlights.append(
            {
                "id": "spend_forecast",
                "kind": "forecast",
                "severity": "warning" if (trend_pct is not None and trend_pct >= 25.0) else "info",
                "title": "30-Day Spend Forecast",
                "metric": f"{_fmt_usd(projected_30d)}/mo",
                "detail": f"Projected next-30-day API burn (~{_fmt_usd(annualized_usd)}/yr annualized). {trend_note}",
                "action": "Review model mix and cache hit ratio if spend growth outpaces seat growth."
                if (trend_pct is not None and trend_pct >= 20.0)
                else None,
            }
        )
    else:
        projected_30d = 0.0
        annualized_usd = 0.0

    # 2. Daily spend anomaly detection (spikes and drops, weekday/weekend-aware)
    anomalies = _detect_spend_anomalies(daily, daily_costs)
    spikes = [a for a in anomalies if a["direction"] == "spike"]
    drops = [a for a in anomalies if a["direction"] == "drop"]

    if spikes:
        top_anom = max(spikes, key=lambda a: a["z_score"])
        highlights.append(
            {
                "id": "spend_anomaly",
                "kind": "anomaly",
                "severity": "warning",
                "title": f"{len(spikes)} Spend Spike{'s' if len(spikes) != 1 else ''} Detected",
                "metric": f"+{top_anom['delta_pct']:.0f}% on {top_anom['day'][5:]}",
                "detail": (
                    f"Peak day hit {_fmt_usd(top_anom['value'])} vs. the {_fmt_usd(top_anom['baseline'])}/day "
                    f"baseline ({top_anom['z_score']:.1f}σ above mean)."
                ),
                "action": "Inspect Top Spenders and model mix for batch runs or runaway agent loops.",
            }
        )

    if drops:
        worst_drop = min(drops, key=lambda a: a["z_score"])
        highlights.append(
            {
                "id": "spend_drop_anomaly",
                "kind": "anomaly",
                "severity": "warning",
                "title": f"{len(drops)} Spend Drop{'s' if len(drops) != 1 else ''} Detected",
                "metric": f"{worst_drop['delta_pct']:.0f}% on {worst_drop['day'][5:]}",
                "detail": (
                    f"Spend fell to {_fmt_usd(worst_drop['value'])} vs. the {_fmt_usd(worst_drop['baseline'])}/day "
                    f"baseline ({abs(worst_drop['z_score']):.1f}σ below mean)."
                ),
                "action": "Verify telemetry collectors/exporters and check for provider outages or unpriced models on that date.",
            }
        )

    # 3. Spend concentration & user outliers
    user_costs = [float(u.get("cost_usd", 0.0) or 0.0) for u in top_users if float(u.get("cost_usd", 0.0) or 0.0) > 0]
    median_user_cost = float(median(user_costs)) if user_costs else 0.0
    top5_share_pct = 0.0
    outlier_user_count = 0

    if user_costs and total_cost > 0:
        sorted_costs = sorted(user_costs, reverse=True)
        top_n = max(1, min(5, math.ceil(len(sorted_costs) * 0.1)))
        top_n_sum = sum(sorted_costs[:top_n])
        top5_share_pct = round((top_n_sum / total_cost) * 100.0, 1)
        outlier_user_count = sum(1 for c in user_costs if median_user_cost > 0 and c >= median_user_cost * 2.0)

        if top5_share_pct >= 40.0 and len(user_costs) >= 5:
            median_label = "top-50 median" if len(top_users) >= 50 else "org median"
            highlights.append(
                {
                    "id": "spend_concentration",
                    "kind": "outlier",
                    "severity": "warning" if top5_share_pct >= 60.0 else "info",
                    "title": "Spend Concentration",
                    "metric": f"{top5_share_pct:.0f}% by top {top_n}",
                    "detail": (
                        f"The top {top_n} developer{'s' if top_n != 1 else ''} generated {top5_share_pct:.1f}% "
                        f"of total spend ({median_label} is {_fmt_usd(median_user_cost)}/dev"
                        f"{f', with {outlier_user_count} outlier(s) ≥2× median' if outlier_user_count else ''})."
                    ),
                    "action": "Click top spenders in the table below to check their model choice and cache reuse.",
                }
            )

    # 4. Model cost efficiency insight
    if by_model and total_cost > 0:
        top_model = by_model[0]
        model_cost = float(top_model.get("cost_usd", 0.0) or 0.0)
        model_reqs = int(top_model.get("requests", 0) or 0)
        model_cost_share = round((model_cost / total_cost) * 100.0, 1)
        model_req_share = round((model_reqs / total_requests) * 100.0, 1) if total_requests > 0 else 0.0

        # Also check if any premium model has disproportionately high cost vs request share
        disproportionate = None
        for m in by_model:
            mc = float(m.get("cost_usd", 0.0) or 0.0)
            mr = int(m.get("requests", 0) or 0)
            c_share = (mc / total_cost) * 100.0 if total_cost > 0 else 0.0
            r_share = (mr / total_requests) * 100.0 if total_requests > 0 else 0.0
            if c_share >= 25.0 and r_share > 0 and (c_share / r_share) >= 1.8:
                disproportionate = (m["model"], round(c_share, 1), round(r_share, 1), mc)
                break

        if disproportionate:
            m_name, c_s, r_s, m_usd = disproportionate
            highlights.append(
                {
                    "id": "model_cost_skew",
                    "kind": "opportunity",
                    "severity": "info",
                    "title": "High-Tier Model Cost Skew",
                    "metric": f"{c_s:.0f}% cost / {r_s:.0f}% reqs",
                    "detail": (
                        f"{m_name} drives {c_s:.1f}% of spend ({_fmt_usd(m_usd)}) from only {r_s:.1f}% of requests."
                    ),
                    "action": "Route routine edits or quick Q&A to mid-tier models to trim burn without hurting quality.",
                }
            )
        else:
            highlights.append(
                {
                    "id": "dominant_model",
                    "kind": "benchmark",
                    "severity": "info",
                    "title": "Primary Cost Driver",
                    "metric": f"{model_cost_share:.0f}% of spend",
                    "detail": (
                        f"{top_model['model']} accounts for {model_cost_share:.1f}% of spend "
                        f"and {model_req_share:.1f}% of requests."
                    ),
                    "action": None,
                }
            )

    # 5. Top team per-active-user spend insight
    if len(by_team) >= 2 and total_cost > 0:
        team_per_dev = [
            (
                t["team_name"],
                float(t["cost_usd"]) / max(1, int(t["active_users"])),
                float(t["cost_usd"]),
                int(t["active_users"]),
            )
            for t in by_team
            if int(t.get("active_users", 0) or 0) > 0
        ]
        if len(team_per_dev) >= 2:
            team_per_dev.sort(key=lambda x: x[1], reverse=True)
            hi = team_per_dev[0]
            lo = team_per_dev[-1]
            if lo[1] > 0 and hi[1] / lo[1] >= 1.5:
                highlights.append(
                    {
                        "id": "team_spend_spread",
                        "kind": "benchmark",
                        "severity": "info",
                        "title": "Highest Spend per Developer",
                        "metric": f"{_fmt_usd(hi[1])}/dev",
                        "detail": (
                            f"{hi[0]} averages {_fmt_usd(hi[1])}/active dev ({hi[3]} devs), "
                            f"{hi[1] / lo[1]:.1f}× higher than {lo[0]} ({_fmt_usd(lo[1])}/dev)."
                        ),
                        "action": None,
                    }
                )

    if total_cost == 0:
        headline = (
            f"Recorded API usage cost {_fmt_usd(total_cost)}."
            if total_requests
            else f"No API requests recorded in this {days}-day period."
        )
    elif not forecast:
        headline = f"Recorded API usage cost {_fmt_usd(total_cost)} on the only day with data."
    elif anomalies:
        if spikes and drops:
            anomaly_summary = (
                f"{len(spikes)} spend spike{'s' if len(spikes) != 1 else ''} and "
                f"{len(drops)} spend drop{'s' if len(drops) != 1 else ''}"
            )
        elif spikes:
            anomaly_summary = f"{len(spikes)} daily spend spike{'s' if len(spikes) != 1 else ''}"
        else:
            anomaly_summary = f"{len(drops)} daily spend drop{'s' if len(drops) != 1 else ''}"
        headline = f"Projected 30-day burn is {_fmt_usd(projected_30d)}/mo with {anomaly_summary} flagged."
    else:
        headline = (
            f"Averaging {_fmt_usd(avg_daily_cost)}/day (projected {_fmt_usd(projected_30d)}/mo)"
            f"{f', trending {trend_pct:+.1f}%' if trend_pct is not None else ''}."
        )

    if partial_coverage and total_requests > 0:
        headline = f"{headline.rstrip('.')} ({priced:,} of {total_requests:,} requests priced)."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "avg_daily_cost_usd": round(avg_daily_cost, 2),
            "projected_30d_cost_usd": projected_30d,
            "annualized_cost_usd": annualized_usd,
            "trend_pct": trend_pct,
            "median_user_cost_usd": round(median_user_cost, 2),
            "top_share_pct": top5_share_pct,
            "outlier_user_count": outlier_user_count,
            "anomaly_count": len(anomalies),
        },
        "forecast": forecast,
        "anomalies": anomalies,
    }


def compute_seat_insights(data: dict[str, Any]) -> dict[str, Any]:
    """Compute seat stickiness, effective seat cost, engagement tiers, and team dormancy."""
    summary = data.get("summary", {})
    seats = data.get("seats", [])

    licensed = int(summary.get("licensed_seats", 0) or 0)
    active_7d = int(summary.get("active_7d", 0) or 0)
    active_30d = int(summary.get("active_30d", 0) or 0)
    dormant = int(summary.get("dormant_seats", 0) or 0)
    reclaimable_mo = float(summary.get("reclaimable_monthly_usd", 0.0) or 0.0)
    utilization_pct = float(summary.get("utilization_pct", 0.0) or 0.0)

    highlights: list[dict[str, Any]] = []

    # 1. Stickiness (7d / 30d)
    stickiness_pct = round((active_7d / active_30d) * 100.0, 1) if active_30d > 0 else 0.0

    # 2. Effective cost per active seat vs nominal
    licensed_rows = [s for s in seats if s.get("is_licensed")]
    total_monthly_license_spend = sum(float(s.get("monthly_seat_cost", 0.0) or 0.0) for s in licensed_rows)
    nominal_seat_cost = (total_monthly_license_spend / licensed) if licensed > 0 else 0.0
    effective_seat_cost = (total_monthly_license_spend / active_30d) if active_30d > 0 else 0.0

    # 3. Engagement tier distribution
    active_reqs = [int(s.get("requests", 0) or 0) for s in seats if s.get("status") == "active" and int(s.get("requests", 0) or 0) > 0]
    median_reqs = float(median(active_reqs)) if active_reqs else 0.0
    tier_counts = {"power": 0, "regular": 0, "light": 0, "dormant": 0}
    for s in seats:
        if s.get("status") == "dormant":
            tier_counts["dormant"] += 1
        else:
            reqs = int(s.get("requests", 0) or 0)
            if median_reqs > 0 and reqs >= median_reqs * 1.75:
                tier_counts["power"] += 1
            elif median_reqs > 0 and reqs < max(5.0, median_reqs * 0.35):
                tier_counts["light"] += 1
            else:
                tier_counts["regular"] += 1

    # 4. Team-level utilization breakdown
    team_map: dict[str, dict[str, Any]] = {}
    for s in seats:
        t = s.get("team_name") or "Unassigned"
        entry = team_map.setdefault(
            t,
            {"team_name": t, "total": 0, "active": 0, "dormant": 0, "reclaimable_usd": 0.0},
        )
        entry["total"] += 1
        if s.get("status") == "active":
            entry["active"] += 1
        else:
            entry["dormant"] += 1
            if s.get("is_licensed"):
                entry["reclaimable_usd"] += float(s.get("monthly_seat_cost", 0.0) or 0.0)

    by_team_utilization = []
    for entry in team_map.values():
        util = round((entry["active"] / entry["total"]) * 100.0, 1) if entry["total"] > 0 else 0.0
        by_team_utilization.append(
            {
                "team_name": entry["team_name"],
                "total": entry["total"],
                "active": entry["active"],
                "dormant": entry["dormant"],
                "utilization_pct": util,
                "reclaimable_monthly_usd": round(entry["reclaimable_usd"], 2),
            }
        )
    by_team_utilization.sort(key=lambda x: (x["utilization_pct"], -x["dormant"]))

    # Build highlight cards
    if reclaimable_mo > 0 and dormant > 0:
        annual_reclaim = reclaimable_mo * 12.0
        highlights.append(
            {
                "id": "seat_reclamation",
                "kind": "opportunity",
                "severity": "warning" if dormant >= max(3, licensed * 0.15) else "info",
                "title": "License Reclamation Opportunity",
                "metric": f"{_fmt_usd(annual_reclaim)}/yr",
                "detail": (
                    f"{dormant} dormant seat{'s' if dormant != 1 else ''} represent "
                    f"{_fmt_usd(reclaimable_mo)}/mo ({_fmt_usd(annual_reclaim)}/yr) in idle subscription spend."
                ),
                "action": "Filter the table to Dormant and export CSV to review licenses for reclamation.",
            }
        )

    if active_30d > 0:
        highlights.append(
            {
                "id": "seat_stickiness",
                "kind": "benchmark",
                "severity": "positive" if stickiness_pct >= 75.0 else ("warning" if stickiness_pct < 50.0 else "info"),
                "title": "Weekly Stickiness (7d / 30d)",
                "metric": f"{stickiness_pct:.0f}%",
                "detail": (
                    f"{active_7d} of {active_30d} monthly active developers used a coding agent in the last 7 days "
                    f"({'strong habitual adoption' if stickiness_pct >= 75.0 else 'moderate engagement' if stickiness_pct >= 50.0 else 'sporadic usage'})."
                ),
                "action": "Run an enablement session for Light/Dormant users." if stickiness_pct < 60.0 else None,
            }
        )

    if total_monthly_license_spend > 0 and effective_seat_cost > nominal_seat_cost * 1.1:
        premium_pct = round(((effective_seat_cost - nominal_seat_cost) / nominal_seat_cost) * 100.0, 0)
        highlights.append(
            {
                "id": "effective_seat_cost",
                "kind": "benchmark",
                "severity": "warning" if premium_pct >= 25 else "info",
                "title": "Effective Cost per Active Seat",
                "metric": f"{_fmt_usd(effective_seat_cost)}/mo",
                "detail": (
                    f"Because {licensed - active_30d} seats are inactive, you effectively pay "
                    f"{_fmt_usd(effective_seat_cost)}/active seat vs. {_fmt_usd(nominal_seat_cost)} nominal (+{premium_pct:.0f}%)."
                ),
                "action": None,
            }
        )

    if len(by_team_utilization) >= 2:
        lowest = by_team_utilization[0]
        highest = by_team_utilization[-1]
        if lowest["utilization_pct"] < 80.0 and lowest["dormant"] > 0:
            highlights.append(
                {
                    "id": "lowest_team_util",
                    "kind": "outlier",
                    "severity": "warning" if lowest["utilization_pct"] < 60.0 else "info",
                    "title": "Lowest Team Utilization",
                    "metric": f"{lowest['team_name']} ({lowest['utilization_pct']:.0f}%)",
                    "detail": (
                        f"{lowest['team_name']} has {lowest['dormant']} dormant of {lowest['total']} seats, "
                        f"trailing {highest['team_name']} ({highest['utilization_pct']:.0f}%)."
                    ),
                    "action": f"Check onboarding and agent setup for {lowest['team_name']}.",
                }
            )

    if licensed == 0 and not seats:
        headline = "No seats tracked yet. Import a roster CSV or connect an agent to begin."
    elif reclaimable_mo > 0:
        headline = (
            f"{utilization_pct:.0f}% seat utilization with {stickiness_pct:.0f}% weekly stickiness — "
            f"{_fmt_usd(reclaimable_mo * 12)}/yr reclaimable from {dormant} dormant seats."
        )
    else:
        headline = f"{utilization_pct:.0f}% seat utilization with {stickiness_pct:.0f}% weekly stickiness across {active_30d} active developers."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "stickiness_pct": stickiness_pct,
            "nominal_seat_cost_usd": round(nominal_seat_cost, 2),
            "effective_seat_cost_usd": round(effective_seat_cost, 2),
            "annual_reclaimable_usd": round(reclaimable_mo * 12.0, 2),
            "median_active_requests": round(median_reqs, 0),
            "tiers": tier_counts,
            "by_team_utilization": by_team_utilization,
        },
        "anomalies": [],
    }


def compute_cache_insights(
    data: dict[str, Any], days: int, target_ratio: float = 70.0, *, total_cache_upside_usd: float | None = None,
) -> dict[str, Any]:
    """Compute cache reuse multiplier, drop anomalies, and unrealized savings upside."""
    summary = data.get("summary", {})
    daily = data.get("daily", [])
    by_user = data.get("by_user", [])

    hit_ratio = float(summary.get("cache_hit_ratio_pct", 0.0) or 0.0)
    saved_usd = float(summary.get("estimated_savings_usd", 0.0) or 0.0)
    cache_read = int(summary.get("cache_read_tokens", 0) or 0)
    cache_create = int(summary.get("cache_creation_tokens", 0) or 0)
    uncached = int(summary.get("uncached_input_tokens", 0) or 0)
    total_prompt = cache_read + cache_create + uncached

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    # Explicit reuse has a write denominator. Implicit caching is described by coverage.
    if cache_create > 0:
        reuse_multiplier = round(cache_read / cache_create, 1)
        reuse_mode = "explicit"
        reuse_label = f"{reuse_multiplier:.1f}× prefix reuse"
    elif cache_read > 0:
        reuse_multiplier = round(cache_read / uncached, 1) if uncached > 0 else 0.0
        reuse_mode = "implicit"
        reuse_label = f"{hit_ratio:.1f}% cache coverage"
    else:
        reuse_multiplier = 0.0
        reuse_mode = "none"
        reuse_label = "No cache reads"

    # 2. Estimated savings if developers reach the configured cache hit target
    priced_cache_reads = int(summary.get("priced_cache_reads", cache_read))
    estimate_coverage_complete = priced_cache_reads == cache_read and priced_cache_reads > 0
    avg_savings_per_read_token = saved_usd / priced_cache_reads if estimate_coverage_complete else 0.0
    low_cache_users = [u for u in by_user if float(u.get("cache_hit_ratio_pct", 0.0) or 0.0) < 50.0]
    potential_available = total_cache_upside_usd is not None
    potential_extra_usd = round(total_cache_upside_usd or 0.0, 6)

    # 3. Daily cache hit drop anomalies
    daily_ratios = [float(d.get("cache_hit_ratio_pct", 0.0) or 0.0) for d in daily]
    avg_daily_hit = _mean(daily_ratios)
    std_daily_hit = _stddev(daily_ratios, avg_daily_hit)

    if len(daily_ratios) >= 5 and std_daily_hit > 0:
        for d, ratio in zip(daily, daily_ratios, strict=False):
            z = (ratio - avg_daily_hit) / std_daily_hit
            if z <= -1.8 and (avg_daily_hit - ratio) >= 8.0:
                anomalies.append(
                    {
                        "day": d["day"],
                        "value": round(ratio, 1),
                        "baseline": round(avg_daily_hit, 1),
                        "z_score": round(z, 2),
                        "direction": "drop",
                        "delta_pp": round(ratio - avg_daily_hit, 1),
                    }
                )

    # Build highlight cards
    if cache_read > priced_cache_reads:
        highlights.append({
            "id": "cache_pricing_coverage", "kind": "benchmark", "severity": "warning",
            "title": "Incomplete cache pricing coverage",
            "metric": f"{cache_read - priced_cache_reads:,} unpriced read tokens",
            "detail": "Savings estimates cover cache reads with matching model prices.",
        })
    if total_prompt > 0:
        if hit_ratio >= 75.0:
            reuse_phrase = (
                f"Cache reads were {reuse_multiplier:.1f}× cache writes"
                if reuse_mode == "explicit"
                else f"{hit_ratio:.1f}% of prompt tokens were served from cache"
            )
            highlights.append(
                {
                    "id": "cache_health",
                    "kind": "benchmark",
                    "severity": "positive",
                    "title": "Strong Prompt Cache Efficiency",
                    "metric": f"{hit_ratio:.1f}% hit rate",
                    "detail": (
                        f"{reuse_phrase}, "
                        + (f"saving an estimated {_fmt_usd(saved_usd)} on priced reads in this {days}-day period."
                         if priced_cache_reads > 0 else "with savings unavailable at the current pricing coverage.")
                    ),
                    "action": None,
                }
            )
        else:
            highlights.append(
                {
                    "id": "cache_health",
                    "kind": "benchmark",
                    "severity": "warning" if hit_ratio < 55.0 else "info",
                    "title": "Room to Improve Cache Reuse",
                    "metric": reuse_label,
                    "detail": (
                        f"Org hit ratio is {hit_ratio:.1f}% (target ≥{target_ratio:g}%). Short sessions or frequent "
                        f"context resets rebuild the cache before it pays off."
                    ),
                    "action": "Keep related edits in the same session and avoid clearing context mid-task.",
                }
            )

    if potential_extra_usd >= 1.0:
        annualized_upside = potential_extra_usd * (365.0 / max(1, days))
        highlights.append(
            {
                "id": "cache_upside",
                "kind": "opportunity",
                "severity": "info",
                "title": "Unrealized Cache Savings",
                "metric": f"+{_fmt_usd(potential_extra_usd)} ({days}d)",
                "detail": (
                    f"Bringing below-target models toward a {target_ratio:g}% hit ratio could save {_fmt_usd(potential_extra_usd)} "
                    f"(~{_fmt_usd(annualized_upside)}/yr)."
                ),
                "action": "Coach developers highlighted in amber in the table below.",
            }
        )

    if low_cache_users:
        low_prompt_share = (
            round(
                (sum(int(u.get("total_prompt_tokens", 0) or 0) for u in low_cache_users) / total_prompt) * 100.0,
                1,
            )
            if total_prompt > 0
            else 0.0
        )
        highlights.append(
            {
                "id": "low_cache_cohort",
                "kind": "outlier",
                "severity": "warning",
                "title": "Low-Cache Cohort (<50%)",
                "metric": f"{len(low_cache_users)} developer{'s' if len(low_cache_users) != 1 else ''}",
                "detail": (
                    f"{len(low_cache_users)} developer{'s' if len(low_cache_users) != 1 else ''} averaged below 50% "
                    f"cache hit ratio, representing {low_prompt_share:.1f}% of org prompt volume."
                ),
                "action": "Check for noisy dynamic system prompts or single-turn CLI invocations.",
            }
        )

    if anomalies:
        worst = min(anomalies, key=lambda a: a["z_score"])
        highlights.append(
            {
                "id": "cache_drop_anomaly",
                "kind": "anomaly",
                "severity": "warning",
                "title": f"{len(anomalies)} Cache Hit Drop{'s' if len(anomalies) != 1 else ''}",
                "metric": f"{worst['value']:.1f}% on {worst['day'][5:]}",
                "detail": (
                    f"Hit ratio dropped {abs(worst['delta_pp']):.1f}pp below the "
                    f"{worst['baseline']:.1f}% daily average."
                ),
                "action": "Check whether a model switch or prompt template change occurred on that date.",
            }
        )

    if total_prompt == 0:
        headline = f"No prompt token telemetry recorded in the last {days} days."
    else:
        headline = (
            f"Prompt caching saved an estimated {_fmt_usd(saved_usd)} on priced reads ({hit_ratio:.1f}% hit ratio)."
            if priced_cache_reads
            else f"Prompt cache hit ratio was {hit_ratio:.1f}%. Savings are unavailable without priced reads."
        )
        if potential_extra_usd >= 1.0:
            headline += f" Developers could save another {_fmt_usd(potential_extra_usd)}."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "reuse_multiplier": reuse_multiplier,
            "reuse_mode": reuse_mode,
            "reuse_label": reuse_label,
            "target_hit_ratio_pct": target_ratio,
            "avg_daily_hit_ratio_pct": round(avg_daily_hit, 1),
            "potential_extra_savings_usd": potential_extra_usd,
            "potential_extra_savings_available": potential_available,
            "low_cache_user_count": len(low_cache_users),
            "avg_savings_per_read_token": avg_savings_per_read_token,
            "anomaly_count": len(anomalies),
        },
        "anomalies": anomalies,
    }


def _week_gap_days(w1: dict[str, Any], w2: dict[str, Any]) -> int | None:
    s1, s2 = w1.get("week_start"), w2.get("week_start")
    if not isinstance(s1, str) or not isinstance(s2, str):
        return None
    try:
        return (date.fromisoformat(s2) - date.fromisoformat(s1)).days
    except ValueError:
        return None


def compute_adoption_insights(data: dict[str, Any]) -> dict[str, Any]:
    """Compute WAU momentum, next-week forecast, session depth, reliability spikes, and tool friction."""
    weekly = data.get("weekly", [])
    surfaces = data.get("surfaces", [])
    top_tools = data.get("top_tools", [])
    errors = data.get("errors", [])

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    complete_weeks = [w for w in weekly if w.get("is_complete", True)]
    can_project = len(complete_weeks) >= 3
    wau_series = [float(w.get("wau", 0) or 0) for w in complete_weeks]
    err_series = [float(w.get("error_rate_pct", 0.0) or 0.0) for w in weekly]
    latest = weekly[-1] if weekly else None
    prev = weekly[-2] if len(weekly) >= 2 else None
    depth_week = complete_weeks[-1] if complete_weeks else latest

    # 1. WAU Momentum & next-week projection
    wau_slope, wau_intercept = _linear_regression(wau_series)
    projected_next_wau = max(0, round(wau_intercept + wau_slope * len(wau_series))) if can_project else 0
    wau_4w_change_pct: float | None = None
    if len(complete_weeks) >= 5 and _week_gap_days(complete_weeks[-5], complete_weeks[-1]) == 28:
        base_wau = complete_weeks[-5]["wau"]
        if base_wau > 0:
            wau_4w_change_pct = round(((complete_weeks[-1]["wau"] - base_wau) / base_wau) * 100.0, 1)

    hours_per_active_user = (
        round(depth_week["active_hours"] / depth_week["wau"], 1)
        if depth_week and depth_week["wau"] > 0
        else 0.0
    )

    if latest:
        wow_pct = (
            round(((latest["wau"] - prev["wau"]) / prev["wau"]) * 100.0, 1)
            if (
                prev
                and prev["wau"] > 0
                and latest.get("is_complete", True)
                and prev.get("is_complete", True)
                and _week_gap_days(prev, latest) == 7
            )
            else None
        )
        sev = (
            "positive"
            if (wau_4w_change_pct is not None and wau_4w_change_pct >= 10.0)
            else ("warning" if (wau_4w_change_pct is not None and wau_4w_change_pct <= -15.0) else "info")
        )
        highlights.append(
            {
                "id": "wau_momentum",
                "kind": "forecast" if can_project else "trend",
                "severity": sev,
                "title": "Weekly Adoption Forecast" if can_project else "Weekly Active Developers",
                "metric": f"~{projected_next_wau} next full week" if can_project else f"{latest['wau']} active",
                "detail": (
                    f"The latest {'week' if latest.get('is_complete', True) else 'partial week'} reached {latest['wau']} active developers"
                    f"{f' ({wow_pct:+.1f}% WoW)' if wow_pct is not None else ''}"
                    f"{f' and {wau_4w_change_pct:+.1f}% over 4 weeks' if wau_4w_change_pct is not None else ''}."
                ),
                "action": "Investigate drop-off in Seat Utilization if WAU declines two weeks in a row."
                if sev == "warning"
                else None,
            }
        )

        if depth_week:
            week_label = "the latest full week" if complete_weeks else "the latest partial week"
            highlights.append(
                {
                    "id": "session_depth",
                    "kind": "benchmark",
                    "severity": "positive" if hours_per_active_user >= 3.0 else "info",
                    "title": "Engagement Depth",
                    "metric": f"{hours_per_active_user:.1f}h / dev / wk",
                    "detail": (
                        f"Active engineers averaged {depth_week['sessions_per_user']} sessions and "
                        f"{hours_per_active_user:.1f} active coding hours in {week_label}."
                    ),
                    "action": None,
                }
            )

    # 2. API reliability & error spikes
    avg_err = _mean(err_series)
    std_err = _stddev(err_series, avg_err)
    for w in weekly:
        er = float(w.get("error_rate_pct", 0.0) or 0.0)
        if er >= 3.0 and (std_err == 0 or (er - avg_err) / std_err >= 1.5 or er >= 5.0):
            anomalies.append(
                {
                    "week_start": w["week_start"],
                    "error_rate_pct": er,
                    "baseline": round(avg_err, 2),
                }
            )

    if anomalies or (latest and latest["error_rate_pct"] >= 3.0):
        top_err = errors[0]["error_type"] if errors else "unknown"
        peak_week = max(weekly, key=lambda w: w["error_rate_pct"]) if weekly else None
        highlights.append(
            {
                "id": "error_spike",
                "kind": "anomaly",
                "severity": "critical" if (peak_week and peak_week["error_rate_pct"] >= 5.0) else "warning",
                "title": "Elevated API Error Rate",
                "metric": f"{peak_week['error_rate_pct']}% peak" if peak_week else "Elevated",
                "detail": (
                    f"Error rate peaked in week of {peak_week['week_start'][5:] if peak_week else 'recent'} "
                    f"(baseline {avg_err:.2f}%). Top category: {top_err}."
                ),
                "action": "Check provider rate limits or tier quotas for the top error category.",
            }
        )

    # 3. Tool friction signal (lowest accept rate among tools with >= 10 decided calls)
    decided_tools = [
        t
        for t in top_tools
        if t.get("accept_rate_pct") is not None and (int(t.get("accepted", 0)) + int(t.get("rejected", 0))) >= 10
    ]
    if decided_tools:
        lowest_tool = min(decided_tools, key=lambda t: float(t["accept_rate_pct"]))
        if float(lowest_tool["accept_rate_pct"]) < 80.0:
            highlights.append(
                {
                    "id": "tool_friction",
                    "kind": "outlier",
                    "severity": "warning",
                    "title": "Tool Approval Friction",
                    "metric": f"{lowest_tool['tool_name']} ({lowest_tool['accept_rate_pct']}%)",
                    "detail": (
                        f"Developers rejected {lowest_tool['rejected']} of "
                        f"{lowest_tool['accepted'] + lowest_tool['rejected']} {lowest_tool['tool_name']} calls."
                    ),
                    "action": "Review agent permissions or project guidelines for this tool.",
                }
            )

    # 4. Surface mix summary
    total_surface_reqs = sum(int(s.get("requests", 0) or 0) for s in surfaces)
    dominant_surface = None
    if surfaces and total_surface_reqs > 0:
        top_s = surfaces[0]
        share = round((int(top_s["requests"]) / total_surface_reqs) * 100.0, 1)
        dominant_surface = {"surface": top_s["surface"], "share_pct": share}

    if not weekly:
        headline = "No weekly adoption activity recorded yet."
    else:
        assert latest is not None and depth_week is not None
        headline = (
            f"{latest['wau']} weekly active developers averaging {hours_per_active_user:.1f}h/dev "
            f"({depth_week['sessions_per_user']} sessions/dev)."
            + (f" Forecast from full weeks: ~{projected_next_wau} active developers." if can_project else "")
        )

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "projected_next_wau": projected_next_wau,
            "wau_4w_change_pct": wau_4w_change_pct,
            "hours_per_active_user": hours_per_active_user,
            "avg_error_rate_pct": round(avg_err, 2),
            "dominant_surface": dominant_surface,
            "anomaly_count": len(anomalies),
        },
        "anomalies": anomalies,
    }


def _fmt_bytes(num_bytes: float) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def compute_platform_health_insights(data: dict[str, Any], days: int) -> dict[str, Any]:
    """Compute operational insights, anomalies, and health benchmarks for Metis itself."""
    summary = data.get("summary", {})
    runtime = data.get("runtime", {})
    daily = data.get("daily", [])
    dlq_summary = data.get("dlq_summary", {})
    snapshots = data.get("snapshots", [])

    total_requests = int(summary.get("total_requests", 0) or 0)
    error_5xx = int(summary.get("error_5xx", 0) or 0)
    error_rate_pct = float(summary.get("error_rate_pct", 0.0) or 0.0)
    rate_limited = int(summary.get("rate_limited_count", 0) or 0)
    avg_latency_ms = float(summary.get("avg_latency_ms", 0.0) or 0.0)
    total_bw = int(summary.get("total_bandwidth_bytes", 0) or 0)

    messages_received = int(summary.get("messages_received", 0) or 0)
    messages_consumed = int(summary.get("messages_consumed", 0) or 0)
    messages_deduped = int(summary.get("messages_deduplicated", 0) or 0)
    dlq_count = int(summary.get("dlq_count", 0) or 0)
    flush_errors = int(summary.get("flush_errors", 0) or 0)
    publish_timeouts = int(summary.get("publish_timeouts", 0) or 0)

    login_success = int(summary.get("login_success_count", 0) or 0)
    login_failures = int(summary.get("login_failure_count", 0) or 0)
    quarantined_dlq = int(dlq_summary.get("quarantined", 0) or 0)

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    # 1. Dead-letter queue status
    if quarantined_dlq > 0:
        sev = "critical" if quarantined_dlq >= 10 else "warning"
        highlights.append(
            {
                "id": "platform_dlq_quarantined",
                "kind": "anomaly",
                "severity": sev,
                "title": "Unresolved Dead-Letter Queue Events",
                "metric": f"{quarantined_dlq:,} quarantined",
                "detail": (
                    f"{dlq_count:,} total DLQ event{'s' if dlq_count != 1 else ''} recorded in the "
                    f"last {days}d ({quarantined_dlq:,} still quarantined). Quarantine preserves "
                    "pipeline throughput while isolating malformed or out-of-range payloads."
                ),
                "action": "Inspect the DLQ table below and acknowledge or resolve items once root-caused.",
            }
        )
    elif dlq_count == 0 and messages_consumed > 0:
        highlights.append(
            {
                "id": "platform_dlq_clean",
                "kind": "benchmark",
                "severity": "positive",
                "title": "Zero Dead-Letter Queue Failures",
                "metric": f"{messages_consumed:,} msgs clean",
                "detail": (
                    f"All {messages_consumed:,} processed telemetry messages cleared validation "
                    "and database ingestion without any DLQ quarantines."
                ),
            }
        )

    # 2. Admin login security signal
    total_auth = login_success + login_failures
    fail_ratio = (login_failures / total_auth * 100.0) if total_auth > 0 else 0.0
    if login_failures >= 5 or (login_failures >= 2 and fail_ratio >= 25.0):
        highlights.append(
            {
                "id": "platform_auth_failures",
                "kind": "anomaly",
                "severity": "critical" if login_failures >= 10 else "warning",
                "title": "Elevated Failed Admin Logins",
                "metric": f"{login_failures:,} failed ({fail_ratio:.0f}%)",
                "detail": (
                    f"{login_failures:,} failed login attempt{'s' if login_failures != 1 else ''} "
                    f"against {login_success:,} successful admin sign-in{'s' if login_success != 1 else ''}."
                ),
                "action": "Review source IPs in the Admin Login Activity table and restrict dashboard exposure.",
            }
        )

    # 3. Server error rate / rate limiting / stream issues
    if error_5xx > 0 or error_rate_pct >= 2.0:
        highlights.append(
            {
                "id": "platform_http_errors",
                "kind": "anomaly",
                "severity": "critical" if (error_5xx >= 10 or error_rate_pct >= 5.0) else "warning",
                "title": "Elevated Metis HTTP Error Rate",
                "metric": f"{error_rate_pct:.2f}% ({error_5xx:,} 5xx)",
                "detail": (
                    f"Metis returned {error_5xx:,} 5xx server error{'s' if error_5xx != 1 else ''} "
                    f"across {total_requests:,} total requests (avg latency {avg_latency_ms:.0f} ms)."
                ),
                "action": "Check Endpoint Group breakdown below to isolate failing OTLP or dashboard routes.",
            }
        )
    elif rate_limited > 0:
        highlights.append(
            {
                "id": "platform_rate_limits",
                "kind": "outlier",
                "severity": "warning",
                "title": "Ingest Rate Limit Triggered",
                "metric": f"{rate_limited:,} throttled (429)",
                "detail": (
                    f"Per-IP OTLP rate limiting rejected {rate_limited:,} request{'s' if rate_limited != 1 else ''}. "
                    "This typically happens when many developers share a NAT gateway or corporate proxy."
                ),
                "action": "Consider increasing INGEST_RATE_LIMIT_PER_MIN if legitimate exporters are sharing an egress IP.",
            }
        )

    # 4. Pipeline flush health & deduplication efficiency
    if flush_errors > 0 or publish_timeouts > 0:
        highlights.append(
            {
                "id": "platform_pipeline_errors",
                "kind": "anomaly",
                "severity": "warning",
                "title": "Ingest Pipeline Backpressure",
                "metric": f"{flush_errors + publish_timeouts:,} incidents",
                "detail": (
                    f"Recorded {flush_errors:,} database batch flush error{'s' if flush_errors != 1 else ''} "
                    f"and {publish_timeouts:,} stream publish timeout{'s' if publish_timeouts != 1 else ''}."
                ),
                "action": "Check PostgreSQL connection pool sizing and Redpanda broker latency.",
            }
        )
    elif messages_received > 0 and messages_deduped > 0:
        dedup_pct = round((messages_deduped / max(1, messages_consumed + messages_deduped)) * 100.0, 1)
        if dedup_pct >= 1.0:
            highlights.append(
                {
                    "id": "platform_dedup_savings",
                    "kind": "benchmark",
                    "severity": "info",
                    "title": "Replay & Retry Deduplication Active",
                    "metric": f"{messages_deduped:,} dupes ({dedup_pct:.1f}%)",
                    "detail": (
                        f"Idempotent ingest prevented {messages_deduped:,} duplicate telemetry "
                        "records from inflating spend or request counts."
                    ),
                }
            )

    # 5. Daily bandwidth anomaly detection (z-score >= 1.8)
    daily_bw = [float((d.get("bytes_in", 0) or 0) + (d.get("bytes_out", 0) or 0)) for d in daily]
    avg_daily_bw = _mean(daily_bw)
    std_daily_bw = _stddev(daily_bw, avg_daily_bw)
    if len(daily_bw) >= 5 and std_daily_bw > 0:
        for d, bw in zip(daily, daily_bw, strict=False):
            z = (bw - avg_daily_bw) / std_daily_bw
            if z >= 1.8 and bw >= avg_daily_bw * 1.3:
                delta_pct = round(((bw - avg_daily_bw) / avg_daily_bw) * 100.0, 0) if avg_daily_bw > 0 else 0.0
                anomalies.append(
                    {
                        "day": d["day"],
                        "value": int(bw),
                        "baseline": int(avg_daily_bw),
                        "z_score": round(z, 2),
                        "direction": "spike",
                        "delta_pct": delta_pct,
                    }
                )
        if anomalies:
            top_anom = max(anomalies, key=lambda a: a["z_score"])
            highlights.append(
                {
                    "id": "platform_bandwidth_spike",
                    "kind": "anomaly",
                    "severity": "info",
                    "title": f"{len(anomalies)} Bandwidth Spike{'s' if len(anomalies) != 1 else ''} Detected",
                    "metric": f"+{top_anom['delta_pct']:.0f}% on {top_anom['day'][5:]}",
                    "detail": (
                        f"Peak day transferred {_fmt_bytes(top_anom['value'])} vs. the "
                        f"{_fmt_bytes(top_anom['baseline'])}/day baseline ({top_anom['z_score']:.1f}σ)."
                    ),
                }
            )

    # 6. Instance resource & DB pool utilization check
    pool_max = int(runtime.get("db_pool_max", 0) or 0)
    pool_in_use = int(runtime.get("db_pool_in_use", 0) or 0)
    pool_util_pct = round((pool_in_use / pool_max) * 100.0, 1) if pool_max > 0 else 0.0
    db_ping_ms = float(runtime.get("db_ping_ms", 0.0) or 0.0)
    if pool_util_pct >= 75.0 or db_ping_ms >= 50.0:
        highlights.append(
            {
                "id": "platform_db_pressure",
                "kind": "outlier",
                "severity": "warning",
                "title": "Database Pool or Latency Pressure",
                "metric": f"{pool_in_use}/{pool_max} pool · {db_ping_ms:.1f} ms",
                "detail": (
                    f"PostgreSQL pool is at {pool_util_pct:.0f}% utilization with {db_ping_ms:.1f} ms ping latency."
                ),
                "action": "Check long-running analytics queries or increase pool max_size.",
            }
        )

    peak_rss_mb = max((float(s.get("memory_rss_mb", 0.0) or 0.0) for s in snapshots), default=float(runtime.get("memory_rss_mb", 0.0) or 0.0))

    if total_requests == 0 and messages_consumed == 0:
        headline = "Metis instance is online and ready — telemetry will populate as requests arrive."
    else:
        status_label = str(runtime.get("status", "healthy")).capitalize()
        headline = (
            f"Instance {status_label}: {total_requests:,} HTTP requests ({_fmt_bytes(total_bw)} total bandwidth), "
            f"{messages_consumed:,} messages processed, {quarantined_dlq:,} quarantined DLQ events."
        )

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "avg_daily_bandwidth_bytes": round(avg_daily_bw),
            "pool_utilization_pct": pool_util_pct,
            "peak_memory_rss_mb": round(peak_rss_mb, 1),
            "login_failure_rate_pct": round(fail_ratio, 1),
            "anomaly_count": len(anomalies),
        },
        "anomalies": anomalies,
    }


def compute_content_capture_insights(data: dict[str, Any], days: int) -> dict[str, Any]:
    """Compute derived insights from aggregated prompt/content captures and session correlations."""
    summary = data.get("summary", {})
    by_intent = data.get("by_intent", [])
    by_length_bucket = data.get("by_length_bucket", [])

    total_captures = int(summary.get("total_captures", 0) or 0)
    unique_sessions = int(summary.get("unique_sessions", 0) or 0)
    analyzed_prompts = int(summary.get("analyzed_prompt_count", summary.get("prompt_count", 0)) or 0)
    avg_prompt_chars = float(summary.get("avg_prompt_chars", 0.0) or 0.0)
    median_prompt_chars = float(summary.get("median_prompt_chars", 0.0) or 0.0)
    p95_prompt_chars = float(summary.get("p95_prompt_chars", 0.0) or 0.0)
    duplicate_count = int(summary.get("duplicate_prompt_count", 0) or 0)
    duplicate_rate_pct = float(summary.get("duplicate_prompt_rate_pct", 0.0) or 0.0)
    code_count = int(summary.get("prompts_with_code_count", 0) or 0)
    code_pct = float(summary.get("prompts_with_code_pct", 0.0) or 0.0)
    sensitive_count = int(summary.get("sensitive_pattern_count", 0) or 0)

    if total_captures == 0:
        return {
            "headline": f"No captured prompts or responses in the last {days} days.",
            "highlights": [],
            "metrics": {
                "dominant_intent": None,
                "dominant_intent_share_pct": 0.0,
                "avg_prompt_chars": 0,
                "p95_prompt_chars": 0,
                "duplicate_prompt_rate_pct": 0.0,
                "prompts_with_code_pct": 0.0,
                "sensitive_pattern_count": 0,
            },
        }

    highlights: list[dict[str, Any]] = []

    # 1. Hygiene alert first when sensitive key/credential patterns are spotted (count only)
    if sensitive_count > 0:
        highlights.append(
            {
                "id": "capture_sensitive_hygiene",
                "kind": "anomaly",
                "severity": "warning",
                "title": "Potential Secrets in Captured Content",
                "metric": f"{sensitive_count:,} payload{'s' if sensitive_count != 1 else ''}",
                "detail": (
                    f"{sensitive_count:,} captured payload{'s' if sensitive_count != 1 else ''} matched "
                    "known API key or private-key patterns. Raw values are never shown in insights."
                ),
                "action": "Rotate exposed credentials or enable Privacy-First mode in Workspace Settings.",
            }
        )

    # 2. Dominant prompt intent / developer workflow
    non_empty_intents = [row for row in by_intent if int(row.get("captures", 0) or 0) > 0]
    dominant_row = max(non_empty_intents, key=lambda r: int(r.get("captures", 0) or 0), default=None)
    dominant_intent = str(dominant_row["label"]) if dominant_row else None
    dominant_share_pct = float(dominant_row.get("share_pct", 0.0) or 0.0) if dominant_row else 0.0
    if dominant_row:
        dom_captures = int(dominant_row.get("captures", 0) or 0)
        dom_avg_chars = round(float(dominant_row.get("avg_prompt_chars", 0.0) or 0.0))
        dom_cost = float(dominant_row.get("avg_session_cost_usd", 0.0) or 0.0)
        cost_note = (
            f" Correlated sessions averaged {_fmt_usd(dom_cost)} per session."
            if dom_cost > 0
            else ""
        )
        highlights.append(
            {
                "id": "capture_dominant_intent",
                "kind": "trend",
                "severity": "info",
                "title": f"Top Workflow: {dominant_row['label']}",
                "metric": f"{dominant_share_pct:.1f}% ({dom_captures:,})",
                "detail": (
                    f"{dom_captures:,} of {max(1, analyzed_prompts):,} analyzed prompts focus on "
                    f"{dominant_row['label'].lower()} (avg {dom_avg_chars:,} chars).{cost_note}"
                ),
            }
        )

    # 3. Repeated / retry prompt friction signal
    if duplicate_count > 0:
        severity = "warning" if duplicate_rate_pct >= 12.0 else "info"
        highlights.append(
            {
                "id": "capture_retry_friction",
                "kind": "anomaly",
                "severity": severity,
                "title": "Repeated Prompt / Retry Friction",
                "metric": f"{duplicate_rate_pct:.1f}% ({duplicate_count:,})",
                "detail": (
                    f"{duplicate_count:,} prompt{'s' if duplicate_count != 1 else ''} repeated an earlier prompt "
                    "verbatim or near-verbatim, often signaling manual retries or missing context."
                ),
                "action": (
                    "Inspect repeated sessions to add project rules/templates or refine agent instructions."
                    if duplicate_rate_pct >= 12.0
                    else None
                ),
            }
        )

    # 4. Prompt verbosity vs correlated session token/cost efficiency
    short_med = [
        b
        for b in by_length_bucket
        if b.get("bucket") in {"short", "medium"} and int(b.get("captures", 0) or 0) > 0
    ]
    long_very = [
        b
        for b in by_length_bucket
        if b.get("bucket") in {"long", "very_long"} and int(b.get("captures", 0) or 0) > 0
    ]
    sm_sessions = sum(int(b.get("captures", 0) or 0) for b in short_med)
    lv_sessions = sum(int(b.get("captures", 0) or 0) for b in long_very)
    sm_avg_tokens = (
        sum(float(b.get("avg_session_tokens", 0.0) or 0.0) * int(b.get("captures", 0) or 0) for b in short_med)
        / sm_sessions
        if sm_sessions > 0
        else 0.0
    )
    lv_avg_tokens = (
        sum(float(b.get("avg_session_tokens", 0.0) or 0.0) * int(b.get("captures", 0) or 0) for b in long_very)
        / lv_sessions
        if lv_sessions > 0
        else 0.0
    )
    sm_avg_cost = (
        sum(float(b.get("avg_session_cost_usd", 0.0) or 0.0) * int(b.get("captures", 0) or 0) for b in short_med)
        / sm_sessions
        if sm_sessions > 0
        else 0.0
    )
    lv_avg_cost = (
        sum(float(b.get("avg_session_cost_usd", 0.0) or 0.0) * int(b.get("captures", 0) or 0) for b in long_very)
        / lv_sessions
        if lv_sessions > 0
        else 0.0
    )
    if sm_sessions > 0 and lv_sessions > 0 and sm_avg_tokens > 0 and lv_avg_tokens > 0:
        ratio = lv_avg_tokens / sm_avg_tokens
        cost_part = (
            f" ({_fmt_usd(lv_avg_cost)} vs {_fmt_usd(sm_avg_cost)} avg session spend)"
            if sm_avg_cost > 0 and lv_avg_cost > 0
            else ""
        )
        highlights.append(
            {
                "id": "capture_length_efficiency",
                "kind": "opportunity",
                "severity": "warning" if ratio >= 2.0 else "info",
                "title": "Prompt Size vs. Token Consumption",
                "metric": f"{ratio:.1f}x tokens on 1k+ char prompts",
                "detail": (
                    f"Prompts ≥1,000 chars correlate with {round(lv_avg_tokens):,} session tokens vs "
                    f"{round(sm_avg_tokens):,} for shorter prompts{cost_part}."
                ),
                "action": "Trim pasted logs and reference file paths instead when context grows large."
                if ratio >= 2.0
                else None,
            }
        )
    elif p95_prompt_chars >= 2000:
        highlights.append(
            {
                "id": "capture_length_efficiency",
                "kind": "opportunity",
                "severity": "info",
                "title": "Long-Tail Context Prompts",
                "metric": f"P95 {round(p95_prompt_chars):,} chars",
                "detail": (
                    f"95th-percentile prompt length is {round(p95_prompt_chars):,} chars vs a "
                    f"{round(median_prompt_chars):,}-char median."
                ),
            }
        )

    # 5. Code & stack-trace context rate
    if code_count > 0:
        highlights.append(
            {
                "id": "capture_code_context",
                "kind": "benchmark",
                "severity": "info",
                "title": "Code & Trace Context Share",
                "metric": f"{code_pct:.1f}% ({code_count:,})",
                "detail": (
                    f"{code_count:,} prompt{'s' if code_count != 1 else ''} included fenced code, "
                    "stack traces, or inline source definitions."
                ),
            }
        )

    session_part = (
        f" across {unique_sessions:,} session{'s' if unique_sessions != 1 else ''}"
        if unique_sessions > 0
        else ""
    )
    if sensitive_count > 0:
        headline = (
            f"Hygiene notice: {sensitive_count:,} captured prompt{'s' if sensitive_count != 1 else ''} "
            f"matched secret patterns across {total_captures:,} payloads{session_part}."
        )
    elif dominant_intent:
        headline = (
            f"{total_captures:,} captured payload{'s' if total_captures != 1 else ''}{session_part}; "
            f"{dominant_intent} leads at {dominant_share_pct:.1f}%."
        )
    else:
        headline = f"{total_captures:,} captured payload{'s' if total_captures != 1 else ''}{session_part} in the last {days} days."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "dominant_intent": dominant_intent,
            "dominant_intent_share_pct": round(dominant_share_pct, 1),
            "avg_prompt_chars": round(avg_prompt_chars),
            "p95_prompt_chars": round(p95_prompt_chars),
            "duplicate_prompt_rate_pct": round(duplicate_rate_pct, 1),
            "prompts_with_code_pct": round(code_pct, 1),
            "sensitive_pattern_count": sensitive_count,
        },
    }
