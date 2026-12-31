"""Statistical insights, anomaly detection, forecasting, and calculated metrics.

Pure, deterministic computation over already-aggregated analytics responses so
every report view receives actionable explanations without extra SQL queries.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from statistics import median
from typing import Any

from metis.ingest.providers import PROVIDER_SPECS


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


def _parse_iso_date(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _period_gap_days(p1: dict[str, Any], p2: dict[str, Any]) -> int | None:
    d1 = _parse_iso_date(p1.get("period_start") or p1.get("week_start"))
    d2 = _parse_iso_date(p2.get("period_start") or p2.get("week_start"))
    if d1 is None or d2 is None:
        return None
    return (d2 - d1).days


def _month_diff(p1: dict[str, Any], p2: dict[str, Any]) -> int | None:
    d1 = _parse_iso_date(p1.get("period_start") or p1.get("week_start"))
    d2 = _parse_iso_date(p2.get("period_start") or p2.get("week_start"))
    if d1 is None or d2 is None:
        return None
    return (d2.year * 12 + d2.month) - (d1.year * 12 + d1.month)


def compute_adoption_insights(data: dict[str, Any], interval: str = "week") -> dict[str, Any]:
    """Compute active-developer momentum, next-period forecast, session depth, reliability spikes, and tool friction."""
    norm_interval = interval if interval in {"day", "week", "month"} else "week"
    raw_periods = data.get("periods")
    if raw_periods is None:
        raw_periods = data.get("weekly", [])

    periods: list[dict[str, Any]] = []
    for row in raw_periods or []:
        p_start = str(row.get("period_start") or row.get("week_start") or "")
        active_users = int(row.get("active_users") if "active_users" in row else (row.get("wau", 0) or 0))
        periods.append(
            {
                **row,
                "period_start": p_start,
                "active_users": active_users,
            }
        )

    surfaces = data.get("surfaces", [])
    top_tools = data.get("top_tools", [])
    errors = data.get("errors", [])

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    interval_meta = {
        "day": {
            "noun": "day",
            "adj": "Daily",
            "short": "day",
            "pop_label": "DoD",
            "depth_positive_hours": 0.5,
            "lookback_steps": 7,
            "lookback_label": "7 days",
        },
        "week": {
            "noun": "week",
            "adj": "Weekly",
            "short": "wk",
            "pop_label": "WoW",
            "depth_positive_hours": 3.0,
            "lookback_steps": 4,
            "lookback_label": "4 weeks",
        },
        "month": {
            "noun": "month",
            "adj": "Monthly",
            "short": "mo",
            "pop_label": "MoM",
            "depth_positive_hours": 12.0,
            "lookback_steps": 3,
            "lookback_label": "3 months",
        },
    }[norm_interval]
    unit_noun = str(interval_meta["noun"])
    adj_noun = str(interval_meta["adj"])
    short_unit = str(interval_meta["short"])
    pop_label = str(interval_meta["pop_label"])
    depth_positive_hours = float(interval_meta["depth_positive_hours"])
    lookback_steps = int(interval_meta["lookback_steps"])
    lookback_label = str(interval_meta["lookback_label"])

    def _is_adjacent(p1: dict[str, Any], p2: dict[str, Any]) -> bool:
        if norm_interval == "day":
            return _period_gap_days(p1, p2) == 1
        if norm_interval == "month":
            return _month_diff(p1, p2) == 1
        return _period_gap_days(p1, p2) == 7

    def _matches_lookback(p1: dict[str, Any], p2: dict[str, Any]) -> bool:
        if norm_interval == "day":
            return _period_gap_days(p1, p2) == lookback_steps
        if norm_interval == "month":
            return _month_diff(p1, p2) == lookback_steps
        return _period_gap_days(p1, p2) == 28

    complete_periods = [p for p in periods if p.get("is_complete", True)]
    can_project = len(complete_periods) >= 3
    active_series = [float(p.get("active_users", 0) or 0) for p in complete_periods]
    err_series = [float(p.get("error_rate_pct", 0.0) or 0.0) for p in periods]
    latest = periods[-1] if periods else None
    prev = periods[-2] if len(periods) >= 2 else None
    depth_period = complete_periods[-1] if complete_periods else latest

    # 1. Active developer momentum & next-period projection
    slope, intercept = _linear_regression(active_series)
    projected_next = max(0, round(intercept + slope * len(active_series))) if can_project else 0
    period_change_pct: float | None = None
    if len(complete_periods) >= lookback_steps + 1 and _matches_lookback(
        complete_periods[-(lookback_steps + 1)], complete_periods[-1]
    ):
        base_users = complete_periods[-(lookback_steps + 1)]["active_users"]
        if base_users > 0:
            period_change_pct = round(
                ((complete_periods[-1]["active_users"] - base_users) / base_users) * 100.0, 1
            )
    wau_4w_change_pct = period_change_pct if norm_interval == "week" else None

    hours_per_active_user = (
        round(float(depth_period.get("active_hours", 0.0) or 0.0) / depth_period["active_users"], 1)
        if depth_period and depth_period["active_users"] > 0
        else 0.0
    )

    if latest:
        pop_pct = (
            round(((latest["active_users"] - prev["active_users"]) / prev["active_users"]) * 100.0, 1)
            if (
                prev
                and prev["active_users"] > 0
                and latest.get("is_complete", True)
                and prev.get("is_complete", True)
                and _is_adjacent(prev, latest)
            )
            else None
        )
        sev = (
            "positive"
            if (period_change_pct is not None and period_change_pct >= 10.0)
            else ("warning" if (period_change_pct is not None and period_change_pct <= -15.0) else "info")
        )
        highlights.append(
            {
                "id": "wau_momentum",
                "kind": "forecast" if can_project else "trend",
                "severity": sev,
                "title": f"{adj_noun} Adoption Forecast" if can_project else f"{adj_noun} Active Developers",
                "metric": f"~{projected_next} next full {unit_noun}" if can_project else f"{latest['active_users']} active",
                "detail": (
                    f"The latest {unit_noun if latest.get('is_complete', True) else f'partial {unit_noun}'} "
                    f"reached {latest['active_users']} active developers"
                    f"{f' ({pop_pct:+.1f}% {pop_label})' if pop_pct is not None else ''}"
                    f"{f' and {period_change_pct:+.1f}% over {lookback_label}' if period_change_pct is not None else ''}."
                ),
                "action": (
                    "Investigate drop-off in Seat Utilization if WAU declines two weeks in a row."
                    if norm_interval == "week"
                    else f"Investigate drop-off in Seat Utilization if active developers decline across consecutive {unit_noun}s."
                )
                if sev == "warning"
                else None,
            }
        )

        if depth_period:
            period_label = f"the latest full {unit_noun}" if complete_periods else f"the latest partial {unit_noun}"
            highlights.append(
                {
                    "id": "session_depth",
                    "kind": "benchmark",
                    "severity": "positive" if hours_per_active_user >= depth_positive_hours else "info",
                    "title": "Engagement Depth",
                    "metric": f"{hours_per_active_user:.1f}h / dev / {short_unit}",
                    "detail": (
                        f"Active engineers averaged {depth_period.get('sessions_per_user', 0)} sessions and "
                        f"{hours_per_active_user:.1f} active coding hours in {period_label}."
                    ),
                    "action": None,
                }
            )

    # 2. API reliability & error spikes
    avg_err = _mean(err_series)
    std_err = _stddev(err_series, avg_err)
    for p in periods:
        er = float(p.get("error_rate_pct", 0.0) or 0.0)
        if er >= 3.0 and (std_err == 0 or (er - avg_err) / std_err >= 1.5 or er >= 5.0):
            anomalies.append(
                {
                    "week_start": p["period_start"],
                    "period_start": p["period_start"],
                    "error_rate_pct": er,
                    "baseline": round(avg_err, 2),
                }
            )

    if anomalies or (latest and float(latest.get("error_rate_pct", 0.0) or 0.0) >= 3.0):
        top_err = errors[0]["error_type"] if errors else "unknown"
        peak_period = max(periods, key=lambda p: float(p.get("error_rate_pct", 0.0) or 0.0)) if periods else None
        if peak_period:
            peak_ref = (
                peak_period["period_start"][:7]
                if norm_interval == "month"
                else peak_period["period_start"][5:]
            )
            peak_phrase = (
                f"day {peak_ref}"
                if norm_interval == "day"
                else (f"month {peak_ref}" if norm_interval == "month" else f"week of {peak_ref}")
            )
            peak_rate = peak_period.get("error_rate_pct", 0.0)
        else:
            peak_phrase = "recent period"
            peak_rate = None
        highlights.append(
            {
                "id": "error_spike",
                "kind": "anomaly",
                "severity": "critical" if (peak_period and float(peak_period.get("error_rate_pct", 0.0) or 0.0) >= 5.0) else "warning",
                "title": "Elevated API Error Rate",
                "metric": f"{peak_rate}% peak" if peak_rate is not None else "Elevated",
                "detail": (
                    f"Error rate peaked in {peak_phrase} "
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

    if not periods:
        headline = f"No {adj_noun.lower()} adoption activity recorded yet."
    else:
        assert latest is not None and depth_period is not None
        headline = (
            f"{latest['active_users']} {adj_noun.lower()} active developers averaging {hours_per_active_user:.1f}h/dev "
            f"({depth_period.get('sessions_per_user', 0)} sessions/dev)."
            + (
                f" Forecast from full {unit_noun}s: ~{projected_next} active developers."
                if can_project
                else ""
            )
        )

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "interval": norm_interval,
            "projected_next_wau": projected_next,
            "projected_next_active_users": projected_next,
            "wau_4w_change_pct": wau_4w_change_pct,
            "period_change_pct": period_change_pct,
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



_VERSION_PART_RE = re.compile(r"^v?(\d+(?:\.\d+)+)")


def _agent_label(agent_type: str) -> str:
    spec = PROVIDER_SPECS.get(agent_type)
    return str(spec["name"]) if spec and spec.get("name") else agent_type


def _parse_semver(version: str) -> tuple[int, ...] | None:
    match = _VERSION_PART_RE.match(version.strip())
    if not match:
        return None
    parts = [int(p) for p in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def compute_reliability_insights(data: dict[str, Any], days: int = 30) -> dict[str, Any]:
    """Compute latency spikes, 429/529 rate-limit bursts, error anomalies, and client-version drift."""
    latency_rel = data.get("latency_reliability", {})
    summary = latency_rel.get("summary", {})
    by_model = latency_rel.get("by_model", [])
    daily = latency_rel.get("daily", [])
    client_versions = data.get("client_versions", [])

    total_requests = int(summary.get("total_requests", 0) or 0)
    timed_requests = int(summary.get("timed_requests", 0) or 0)
    total_errors = int(summary.get("total_errors", 0) or 0)
    rate_limit_errors = int(summary.get("rate_limit_errors", 0) or 0)
    error_rate_pct = float(summary.get("error_rate_pct", 0.0) or 0.0)
    p50_ms = float(summary.get("p50_ms", 0.0) or 0.0)
    p95_ms = float(summary.get("p95_ms", 0.0) or 0.0)

    total_calls = total_requests + total_errors
    rate_limit_share_pct = round((rate_limit_errors / total_errors) * 100.0, 1) if total_errors > 0 else 0.0
    p95_p50_ratio = round(p95_ms / p50_ms, 2) if p50_ms > 0 and p95_ms > 0 else None

    highlights: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []

    if total_calls == 0 and not client_versions:
        return {
            "headline": f"No API request or error telemetry recorded in this {days}-day period.",
            "highlights": [],
            "metrics": {
                "error_rate_pct": 0.0,
                "rate_limit_share_pct": 0.0,
                "p95_ms": 0.0,
                "p95_p50_ratio": None,
                "latency_anomaly_count": 0,
                "rate_limit_burst_count": 0,
                "outdated_client_users": 0,
                "version_fragmentation_providers": 0,
            },
            "anomalies": [],
        }

    # 1. Daily P95 latency spike detection
    timed_days = [
        (d, float(d["p95_ms"]))
        for d in daily
        if int(d.get("timed_requests", 0) or 0) > 0 and d.get("p95_ms") is not None and float(d["p95_ms"]) > 0
    ]
    lat_spikes: list[dict[str, Any]] = []
    if len(timed_days) >= 5:
        p95_vals = [val for _, val in timed_days]
        avg_p95 = _mean(p95_vals)
        std_p95 = _stddev(p95_vals, avg_p95)
        if std_p95 > 0 and avg_p95 > 0:
            for d, val in timed_days:
                z = (val - avg_p95) / std_p95
                if z >= 1.8 and val >= avg_p95 * 1.35 and val >= 1000.0:
                    entry = {
                        "day": d["day"],
                        "metric": "p95_ms",
                        "value": round(val, 1),
                        "baseline": round(avg_p95, 1),
                        "z_score": round(z, 2),
                        "delta_pct": round(((val - avg_p95) / avg_p95) * 100.0, 0),
                    }
                    lat_spikes.append(entry)
                    anomalies.append(entry)

    slowest_model = max(
        (m for m in by_model if int(m.get("timed_requests", 0) or 0) > 0 and float(m.get("p95_ms", 0) or 0) > 0),
        key=lambda m: float(m.get("p95_ms", 0) or 0),
        default=None,
    )

    if lat_spikes:
        top_lat = max(lat_spikes, key=lambda a: a["z_score"])
        highlights.append(
            {
                "id": "reliability_p95_spike",
                "kind": "anomaly",
                "severity": "critical"
                if top_lat["value"] >= max(10000.0, top_lat["baseline"] * 2.5)
                else "warning",
                "title": f"{len(lat_spikes)} P95 Latency Spike{'s' if len(lat_spikes) != 1 else ''} Detected",
                "metric": f"{round(top_lat['value']):,} ms on {top_lat['day'][5:]}",
                "detail": (
                    f"P95 latency reached {round(top_lat['value']):,} ms vs. the "
                    f"{round(top_lat['baseline']):,} ms daily baseline (+{top_lat['delta_pct']:.0f}%, "
                    f"{top_lat['z_score']:.1f}σ)."
                ),
                "action": "Inspect the daily latency chart and model breakdown for slow endpoints or oversized contexts.",
            }
        )
    elif p95_ms > 0 and (p95_ms >= 8000.0 or (p95_p50_ratio is not None and p95_p50_ratio >= 4.0 and p95_ms >= 3000.0)):
        model_note = (
            f", led by {slowest_model['model']} ({round(float(slowest_model['p95_ms'])):,} ms)"
            if slowest_model
            else ""
        )
        ratio_note = f" ({p95_p50_ratio:.1f}× the {round(p50_ms):,} ms P50 median)" if p95_p50_ratio is not None else ""
        highlights.append(
            {
                "id": "reliability_tail_latency",
                "kind": "outlier",
                "severity": "warning" if p95_ms >= 10000.0 else "info",
                "title": "High Tail Latency (P95)",
                "metric": f"{round(p95_ms):,} ms P95",
                "detail": f"P95 response time is {round(p95_ms):,} ms{ratio_note}{model_note}.",
                "action": "Compare P50 and P95 by model to route latency-sensitive tasks to faster models.",
            }
        )
    elif p95_ms > 0 and timed_requests > 0:
        highlights.append(
            {
                "id": "reliability_latency_healthy",
                "kind": "benchmark",
                "severity": "positive" if p95_ms <= 5000.0 else "info",
                "title": "Latency Within Normal Range",
                "metric": f"{round(p95_ms):,} ms P95",
                "detail": (
                    f"95% of {timed_requests:,} timed requests completed within {round(p95_ms):,} ms "
                    f"(P50 median {round(p50_ms):,} ms)."
                ),
            }
        )

    # 2. Rate-limit (429/529) burst detection & error rate assessment
    rl_bursts: list[dict[str, Any]] = []
    if len(daily) >= 5:
        rl_series = [float(d.get("rate_limit_errors", 0) or 0) for d in daily]
        avg_rl = _mean(rl_series)
        std_rl = _stddev(rl_series, avg_rl)
        for d, rl_val in zip(daily, rl_series, strict=False):
            if rl_val < 3:
                continue
            z = ((rl_val - avg_rl) / std_rl) if std_rl > 0 else 0.0
            if (std_rl > 0 and z >= 1.8 and rl_val >= max(3.0, avg_rl * 1.5)) or (avg_rl == 0 and rl_val >= 10):
                entry = {
                    "day": d["day"],
                    "metric": "rate_limit_errors",
                    "value": int(rl_val),
                    "baseline": round(avg_rl, 1),
                    "z_score": round(z, 2),
                }
                rl_bursts.append(entry)
                anomalies.append(entry)

    worst_rl_model = max(
        (m for m in by_model if int(m.get("rate_limit_errors", 0) or 0) > 0),
        key=lambda m: int(m.get("rate_limit_errors", 0) or 0),
        default=None,
    )
    model_rl_note = (
        f" Most impacted: {worst_rl_model['model']} ({int(worst_rl_model['rate_limit_errors']):,})."
        if worst_rl_model
        else ""
    )

    if rl_bursts:
        top_burst = max(rl_bursts, key=lambda a: (a["value"], a["z_score"]))
        highlights.append(
            {
                "id": "reliability_rate_limits",
                "kind": "anomaly",
                "severity": "critical" if (top_burst["value"] >= 20 or rate_limit_errors >= 25) else "warning",
                "title": f"Rate-Limit Burst{'s' if len(rl_bursts) != 1 else ''} (429/529)",
                "metric": f"{int(top_burst['value']):,} on {top_burst['day'][5:]}",
                "detail": (
                    f"Recorded {rate_limit_errors:,} rate-limit/overload errors ({rate_limit_share_pct:.1f}% of all errors), "
                    f"peaking at {int(top_burst['value']):,} vs. {top_burst['baseline']:.1f}/day baseline.{model_rl_note}"
                ),
                "action": "Review provider concurrency limits or distribute heavy workloads across tiers.",
            }
        )
    elif rate_limit_errors > 0:
        highlights.append(
            {
                "id": "reliability_rate_limits",
                "kind": "outlier",
                "severity": "critical" if rate_limit_errors >= 25 else "warning",
                "title": "Rate Limits and Overload (429/529)",
                "metric": f"{rate_limit_errors:,} error{'s' if rate_limit_errors != 1 else ''}",
                "detail": (
                    f"{rate_limit_errors:,} rate-limit/overload responses accounted for {rate_limit_share_pct:.1f}% "
                    f"of {total_errors:,} API errors.{model_rl_note}"
                ),
                "action": "Use the model breakdown below to identify models hitting capacity or quota limits.",
            }
        )

    high_err_model = max(
        (
            m
            for m in by_model
            if (int(m.get("requests", 0) or 0) + int(m.get("errors", 0) or 0)) >= 10
            and float(m.get("error_rate_pct", 0.0) or 0.0) >= 3.0
        ),
        key=lambda m: float(m.get("error_rate_pct", 0.0) or 0.0),
        default=None,
    )

    if error_rate_pct >= 2.0:
        model_err_note = (
            f" Highest model error rate: {high_err_model['model']} ({high_err_model['error_rate_pct']}%)."
            if high_err_model
            else ""
        )
        highlights.append(
            {
                "id": "reliability_error_rate",
                "kind": "anomaly" if error_rate_pct >= 5.0 else "outlier",
                "severity": "critical" if error_rate_pct >= 5.0 else "warning",
                "title": "Elevated API Error Rate",
                "metric": f"{error_rate_pct:.2f}%",
                "detail": f"{total_errors:,} errors across {total_calls:,} API calls.{model_err_note}",
                "action": "Inspect failing models and error categories in the breakdown below.",
            }
        )
    elif total_calls > 0 and rate_limit_errors == 0:
        highlights.append(
            {
                "id": "reliability_error_healthy",
                "kind": "benchmark",
                "severity": "positive",
                "title": "High API Reliability",
                "metric": f"{100.0 - error_rate_pct:.2f}% success",
                "detail": f"{total_errors:,} error{'s' if total_errors != 1 else ''} across {total_calls:,} API calls ({error_rate_pct:.2f}% error rate).",
            }
        )

    # 3. Client-version drift detection (per provider)
    by_provider: dict[str, list[tuple[tuple[int, ...], str, int, int]]] = {}
    for row in client_versions:
        ver_str = str(row.get("client_version") or "").strip()
        if not ver_str or ver_str == "unknown":
            continue
        parsed = _parse_semver(ver_str)
        if parsed is None:
            continue
        agent = str(row.get("agent_type") or "unknown")
        users = int(row.get("active_users", 0) or 0)
        reqs = int(row.get("requests", 0) or 0)
        by_provider.setdefault(agent, []).append((parsed, ver_str, users, reqs))

    drift_providers: list[dict[str, Any]] = []
    outdated_client_users = 0
    for agent, entries in by_provider.items():
        distinct_tuples = {item[0] for item in entries}
        if len(distinct_tuples) < 2:
            continue
        latest_tuple = max(distinct_tuples)
        oldest_tuple = min(distinct_tuples)
        latest_str = next(item[1] for item in entries if item[0] == latest_tuple)
        oldest_str = next(item[1] for item in entries if item[0] == oldest_tuple)
        older_users = sum(item[2] for item in entries if item[0] < latest_tuple)
        older_reqs = sum(item[3] for item in entries if item[0] < latest_tuple)
        if older_users > 0 or older_reqs > 0:
            outdated_client_users += older_users
            drift_providers.append(
                {
                    "agent_type": agent,
                    "provider_label": _agent_label(agent),
                    "distinct_versions": len(distinct_tuples),
                    "latest_version": latest_str,
                    "oldest_version": oldest_str,
                    "older_users": older_users,
                    "older_requests": older_reqs,
                }
            )

    if drift_providers:
        worst_drift = max(drift_providers, key=lambda d: (d["older_users"], d["distinct_versions"], d["older_requests"]))
        highlights.append(
            {
                "id": "reliability_client_version_drift",
                "kind": "outlier",
                "severity": "warning"
                if (outdated_client_users >= 3 or worst_drift["distinct_versions"] >= 3)
                else "info",
                "title": "Client Version Drift Detected",
                "metric": f"{outdated_client_users:,} behind ({worst_drift['provider_label']})",
                "detail": (
                    f"{worst_drift['provider_label']} is running {worst_drift['distinct_versions']} distinct versions "
                    f"(latest {worst_drift['latest_version']}, oldest {worst_drift['oldest_version']}); "
                    f"{worst_drift['older_users']:,} active user-version seat{'s' if worst_drift['older_users'] != 1 else ''} "
                    "remain on older releases."
                ),
                "action": "Standardize outdated clients in Client Version Inventory to avoid fixed-bug regressions.",
            }
        )

    if total_calls == 0:
        headline = f"Tracking {len(client_versions)} client version build{'s' if len(client_versions) != 1 else ''} with no API requests in this {days}-day period."
    elif lat_spikes or rl_bursts or error_rate_pct >= 5.0:
        headline = (
            f"Reliability attention needed: {error_rate_pct:.2f}% API error rate "
            f"({rate_limit_errors:,} rate-limit errors)"
            + (f" and {round(p95_ms):,} ms P95 latency." if p95_ms > 0 else ".")
        )
    else:
        p95_note = f" with {round(p95_ms):,} ms P95 latency" if p95_ms > 0 else ""
        headline = f"API reliability at {100.0 - error_rate_pct:.2f}% success ({error_rate_pct:.2f}% error rate){p95_note}."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "error_rate_pct": round(error_rate_pct, 2),
            "rate_limit_share_pct": rate_limit_share_pct,
            "p95_ms": round(p95_ms, 0),
            "p95_p50_ratio": p95_p50_ratio,
            "latency_anomaly_count": len(lat_spikes),
            "rate_limit_burst_count": len(rl_bursts),
            "outdated_client_users": outdated_client_users,
            "version_fragmentation_providers": len(drift_providers),
        },
        "anomalies": anomalies,
    }


def compute_mcp_insights(data: dict[str, Any], days: int = 30) -> dict[str, Any]:
    """Compute failing/slow MCP servers, tool failure-recovery signals, and execution hotspots."""
    mcp = data.get("mcp", {})
    summary = mcp.get("summary", {})
    servers = mcp.get("servers", [])
    tool_hotspots = data.get("tool_hotspots", [])

    total_mcp_calls = int(summary.get("total_mcp_calls", 0) or 0)
    total_tool_calls = int(summary.get("total_tool_calls", 0) or 0)
    mcp_share_pct = float(summary.get("mcp_share_pct", 0.0) or 0.0)
    unique_servers = int(summary.get("unique_servers", 0) or 0)

    highlights: list[dict[str, Any]] = []

    if total_tool_calls == 0 and not servers and not tool_hotspots:
        return {
            "headline": f"No MCP or tool execution telemetry recorded in this {days}-day period.",
            "highlights": [],
            "metrics": {
                "mcp_share_pct": 0.0,
                "unique_servers": 0,
                "failing_server_count": 0,
                "slow_server_count": 0,
                "overall_recovery_rate_pct": None,
                "low_recovery_tool_count": 0,
                "high_failure_tool_count": 0,
            },
        }

    # 1. Failing MCP servers (success_rate_pct < 90% with >= 3 calls)
    failing_servers = [
        s
        for s in servers
        if s.get("success_rate_pct") is not None
        and int(s.get("calls", 0) or 0) >= 3
        and float(s["success_rate_pct"]) < 90.0
    ]
    if failing_servers:
        worst_srv = min(failing_servers, key=lambda s: (float(s["success_rate_pct"]), -int(s.get("calls", 0) or 0)))
        worst_rate = float(worst_srv["success_rate_pct"])
        highlights.append(
            {
                "id": "mcp_failing_servers",
                "kind": "anomaly",
                "severity": "critical" if worst_rate < 75.0 else "warning",
                "title": "Failing MCP Server" if len(failing_servers) == 1 else f"{len(failing_servers)} Failing MCP Servers",
                "metric": f"{worst_srv['server_name']} ({worst_rate:.1f}% ok)",
                "detail": (
                    f"Server '{worst_srv['server_name']}' succeeded on {worst_rate:.1f}% of "
                    f"{int(worst_srv['calls']):,} calls across {int(worst_srv.get('unique_users', 0) or 0):,} "
                    f"developer{'s' if int(worst_srv.get('unique_users', 0) or 0) != 1 else ''}."
                ),
                "action": "Inspect tool hotspots below and verify MCP server authentication, timeouts, or schemas.",
            }
        )

    # 2. Slow MCP servers (>= 2.5s avg or >= 2.5x fleet median when >= 3 timed servers)
    timed_servers = [
        s for s in servers if int(s.get("calls", 0) or 0) >= 3 and float(s.get("avg_duration_ms", 0.0) or 0.0) > 0
    ]
    med_server_ms = float(median(float(s["avg_duration_ms"]) for s in timed_servers)) if len(timed_servers) >= 2 else 0.0
    slow_servers = [
        s
        for s in timed_servers
        if float(s["avg_duration_ms"]) >= 2500.0
        or (len(timed_servers) >= 3 and med_server_ms > 0 and float(s["avg_duration_ms"]) >= max(1500.0, med_server_ms * 2.5))
    ]
    if slow_servers:
        slowest_srv = max(slow_servers, key=lambda s: float(s["avg_duration_ms"]))
        slowest_ms = float(slowest_srv["avg_duration_ms"])
        median_note = (
            f" vs. {round(med_server_ms):,} ms fleet median"
            if len(timed_servers) >= 2 and med_server_ms > 0
            else ""
        )
        highlights.append(
            {
                "id": "mcp_slow_servers",
                "kind": "outlier",
                "severity": "warning" if slowest_ms >= 5000.0 else "info",
                "title": "Slow MCP Server" if len(slow_servers) == 1 else f"{len(slow_servers)} Slow MCP Servers",
                "metric": f"{slowest_srv['server_name']} ({round(slowest_ms):,} ms)",
                "detail": (
                    f"'{slowest_srv['server_name']}' averaged {round(slowest_ms):,} ms per call "
                    f"across {int(slowest_srv['calls']):,} invocations{median_note}."
                ),
                "action": "Check remote API round-trips, pagination limits, or caching on slow MCP tools.",
            }
        )

    # 3. Same-tool failure-recovery rates within 5 minutes
    total_eligible = sum(int(t.get("eligible_failures", 0) or 0) for t in tool_hotspots)
    total_recovered = sum(int(t.get("followed_by_success", 0) or 0) for t in tool_hotspots)
    overall_recovery_pct = round((total_recovered / total_eligible) * 100.0, 1) if total_eligible > 0 else None
    low_recovery_tools = [
        t
        for t in tool_hotspots
        if int(t.get("eligible_failures", 0) or 0) >= 3
        and (int(t.get("followed_by_success", 0) or 0) / int(t["eligible_failures"])) < 0.5
    ]
    if low_recovery_tools:
        worst_rec = min(
            low_recovery_tools,
            key=lambda t: (
                int(t.get("followed_by_success", 0) or 0) / int(t["eligible_failures"]),
                -int(t["eligible_failures"]),
            ),
        )
        rec_pct = round(
            (int(worst_rec.get("followed_by_success", 0) or 0) / int(worst_rec["eligible_failures"])) * 100.0,
            1,
        )
        highlights.append(
            {
                "id": "mcp_poor_recovery",
                "kind": "anomaly",
                "severity": "critical" if rec_pct < 25.0 else "warning",
                "title": "Poor Tool Failure Recovery",
                "metric": f"{worst_rec['tool_name']} ({rec_pct:.0f}% recovered)",
                "detail": (
                    f"Only {int(worst_rec.get('followed_by_success', 0) or 0):,} of "
                    f"{int(worst_rec['eligible_failures']):,} failed {worst_rec['tool_name']} calls "
                    f"recovered with a successful retry within 5 min (overall recovery {overall_recovery_pct:.1f}%)."
                ),
                "action": "Return clearer actionable errors to the agent or review tool permissions.",
            }
        )
    elif total_eligible >= 5 and overall_recovery_pct is not None and overall_recovery_pct < 50.0:
        highlights.append(
            {
                "id": "mcp_poor_recovery",
                "kind": "anomaly",
                "severity": "warning",
                "title": "Low Overall Tool Recovery",
                "metric": f"{overall_recovery_pct:.1f}% recovered",
                "detail": (
                    f"Across all tools, only {total_recovered:,} of {total_eligible:,} eligible failures "
                    "were followed by a successful retry within 5 minutes."
                ),
                "action": "Inspect Same-Tool Follow-Up Outcomes above to isolate unrecovered failures.",
            }
        )

    # 4. High-failure tool hotspots
    high_fail_tools = [
        t
        for t in tool_hotspots
        if t.get("failure_rate_pct") is not None
        and int(t.get("calls", 0) or 0) >= 5
        and int(t.get("failure_count", 0) or 0) > 0
        and float(t["failure_rate_pct"]) >= 10.0
    ]
    if high_fail_tools:
        top_fail = max(high_fail_tools, key=lambda t: (int(t["failure_count"]), float(t["failure_rate_pct"])))
        fail_rate = float(top_fail["failure_rate_pct"])
        highlights.append(
            {
                "id": "mcp_tool_failures",
                "kind": "outlier",
                "severity": "critical" if fail_rate >= 25.0 else "warning",
                "title": "High Tool Failure Rate",
                "metric": f"{top_fail['tool_name']} ({fail_rate:.1f}%)",
                "detail": (
                    f"{int(top_fail['failure_count']):,} of {int(top_fail['calls']):,} "
                    f"{top_fail['tool_name']} executions failed."
                ),
                "action": "Click the failure count in Tool Latency & Error Hotspots to inspect failing sessions.",
            }
        )

    # 5. Primary healthy MCP server summary
    if servers and not failing_servers and not slow_servers:
        busiest = servers[0]
        succ_note = (
            f" with {busiest['success_rate_pct']}% success rate"
            if busiest.get("success_rate_pct") is not None
            else ""
        )
        highlights.append(
            {
                "id": "mcp_server_health",
                "kind": "benchmark",
                "severity": "positive"
                if (busiest.get("success_rate_pct") is not None and float(busiest["success_rate_pct"]) >= 95.0)
                else "info",
                "title": "Primary MCP Server",
                "metric": str(busiest["server_name"]),
                "detail": (
                    f"{int(busiest.get('unique_users', 0) or 0):,} developers made "
                    f"{int(busiest['calls']):,} calls to '{busiest['server_name']}' "
                    f"({mcp_share_pct:.1f}% total MCP share){succ_note}."
                ),
            }
        )
    elif not servers and tool_hotspots and not high_fail_tools and not low_recovery_tools:
        top_tool = max(tool_hotspots, key=lambda t: int(t.get("calls", 0) or 0))
        highlights.append(
            {
                "id": "mcp_tool_health",
                "kind": "benchmark",
                "severity": "info",
                "title": "Most-Used Tool",
                "metric": str(top_tool["tool_name"]),
                "detail": f"{int(top_tool['calls']):,} executions of {top_tool['tool_name']} across {total_tool_calls:,} total tool calls.",
            }
        )

    if failing_servers or low_recovery_tools:
        issues: list[str] = []
        if failing_servers:
            issues.append(f"{len(failing_servers)} failing MCP server{'s' if len(failing_servers) != 1 else ''}")
        if low_recovery_tools:
            issues.append(f"{len(low_recovery_tools)} low-recovery tool{'s' if len(low_recovery_tools) != 1 else ''}")
        headline = f"{' and '.join(issues).capitalize()} flagged across {total_tool_calls:,} tool events ({mcp_share_pct:.1f}% MCP)."
    elif total_mcp_calls > 0 and servers:
        headline = (
            f"{mcp_share_pct:.1f}% of {total_tool_calls:,} tool events used {unique_servers:,} MCP "
            f"server{'s' if unique_servers != 1 else ''}; top server is {servers[0]['server_name']}."
        )
    else:
        headline = f"{total_tool_calls:,} tool events recorded in this {days}-day period with no MCP-tagged server calls."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "mcp_share_pct": round(mcp_share_pct, 1),
            "unique_servers": unique_servers,
            "failing_server_count": len(failing_servers),
            "slow_server_count": len(slow_servers),
            "overall_recovery_rate_pct": overall_recovery_pct,
            "low_recovery_tool_count": len(low_recovery_tools),
            "high_failure_tool_count": len(high_fail_tools),
        },
    }


def compute_productivity_insights(data: dict[str, Any], days: int = 30) -> dict[str, Any]:
    """Compute delivery/PR trends, CI/merge outcomes, session depth, and code-churn insights."""
    productivity = data.get("productivity", {})
    summary = productivity.get("summary", {})
    daily = productivity.get("daily", [])
    by_team = productivity.get("by_team", [])
    sess = data.get("session_depth", {})
    sess_summary = sess.get("summary", {})
    sess_buckets = sess.get("buckets", [])
    delivery_outcomes = data.get("delivery_outcomes", [])

    loc_added = int(summary.get("loc_added", 0) or 0)
    loc_removed = int(summary.get("loc_removed", 0) or 0)
    net_loc = int(summary.get("net_loc", loc_added - loc_removed) or 0)
    commits = int(summary.get("commits", 0) or 0)
    prs = int(summary.get("prs", 0) or 0)
    tool_events = int(summary.get("tool_events", 0) or 0)
    successful_tools = int(summary.get("successful_tools", 0) or 0)

    total_sessions = int(sess_summary.get("total_sessions", 0) or 0)
    median_turns = float(sess_summary.get("median_turns", 0.0) or 0.0)
    p90_turns = float(sess_summary.get("p90_turns", 0.0) or 0.0)
    avg_duration_min = float(sess_summary.get("avg_duration_min", 0.0) or 0.0)
    model_observed = int(sess_summary.get("model_observed_sessions", 0) or 0)
    multi_model = int(sess_summary.get("multi_model_sessions", 0) or 0)
    multi_model_share_pct = round((multi_model / model_observed) * 100.0, 1) if model_observed > 0 else 0.0

    short_sessions = sum(int(b.get("sessions", 0) or 0) for b in sess_buckets if b.get("bucket") == "1-2 turns")
    short_session_pct = round((short_sessions / total_sessions) * 100.0, 1) if total_sessions > 0 else 0.0
    tool_success_rate_pct = (
        round((successful_tools / tool_events) * 100.0, 1)
        if tool_events > 0 and successful_tools > 0
        else None
    )

    total_imported_prs = sum(int(r.get("pull_requests", 0) or 0) for r in delivery_outcomes)
    total_settled = sum(int(r.get("settled", 0) or 0) for r in delivery_outcomes)
    total_merged = sum(int(r.get("merged", 0) or 0) for r in delivery_outcomes)
    ci_known = sum(int(r.get("ci_known", 0) or 0) for r in delivery_outcomes)
    ci_passed = sum(int(r.get("ci_passed", 0) or 0) for r in delivery_outcomes)
    deployments = sum(int(r.get("deployments", 0) or 0) for r in delivery_outcomes)
    fail_known = sum(int(r.get("failure_known", 0) or 0) for r in delivery_outcomes)
    failed_deploys = sum(int(r.get("failed", 0) or 0) for r in delivery_outcomes)

    pr_merge_rate_pct = round((total_merged / total_settled) * 100.0, 1) if total_settled > 0 else None
    ci_pass_rate_pct = round((ci_passed / ci_known) * 100.0, 1) if ci_known > 0 else None
    deploy_failure_rate_pct = round((failed_deploys / fail_known) * 100.0, 1) if fail_known > 0 else None

    highlights: list[dict[str, Any]] = []

    if (
        total_sessions == 0
        and loc_added == 0
        and loc_removed == 0
        and commits == 0
        and prs == 0
        and tool_events == 0
        and not delivery_outcomes
    ):
        return {
            "headline": f"No code output, tool activity, or session telemetry recorded in this {days}-day period.",
            "highlights": [],
            "metrics": {
                "loc_trend_pct": None,
                "pr_trend_pct": None,
                "short_session_pct": 0.0,
                "multi_model_share_pct": 0.0,
                "tool_success_rate_pct": None,
                "pr_merge_rate_pct": None,
                "ci_pass_rate_pct": None,
                "deploy_failure_rate_pct": None,
            },
        }

    # 1. Daily PR & LOC half-window trends
    loc_trend_pct: float | None = None
    pr_trend_pct: float | None = None
    if len(daily) >= 6:
        mid = len(daily) // 2
        first_loc = _mean([float(d.get("loc_added", 0) or 0) for d in daily[:mid]])
        second_loc = _mean([float(d.get("loc_added", 0) or 0) for d in daily[mid:]])
        if first_loc > 0:
            loc_trend_pct = round(((second_loc - first_loc) / first_loc) * 100.0, 1)

        first_prs = _mean([float(d.get("prs", 0) or 0) for d in daily[:mid]])
        second_prs = _mean([float(d.get("prs", 0) or 0) for d in daily[mid:]])
        if prs >= 4 and first_prs > 0:
            pr_trend_pct = round(((second_prs - first_prs) / first_prs) * 100.0, 1)

    if pr_trend_pct is not None and abs(pr_trend_pct) >= 15.0:
        highlights.append(
            {
                "id": "productivity_pr_trend",
                "kind": "trend",
                "severity": "positive" if pr_trend_pct >= 15.0 else "warning",
                "title": "Pull Request Output Trend",
                "metric": f"{pr_trend_pct:+.1f}% ({prs:,} PRs)",
                "detail": (
                    f"Agent-reported pull requests shifted {pr_trend_pct:+.1f}% between the first and second halves "
                    f"of the {days}-day window ({commits:,} total commits)."
                ),
                "action": "Review Productivity by Team below to see which teams slowed down."
                if pr_trend_pct <= -15.0
                else None,
            }
        )
    elif loc_trend_pct is not None and abs(loc_trend_pct) >= 20.0:
        highlights.append(
            {
                "id": "productivity_loc_trend",
                "kind": "trend",
                "severity": "positive" if loc_trend_pct >= 20.0 else "info",
                "title": "Code Output Trend",
                "metric": f"{loc_trend_pct:+.1f}% LOC added",
                "detail": (
                    f"Daily lines added shifted {loc_trend_pct:+.1f}% across the {days}-day window "
                    f"(+{loc_added:,} added, -{loc_removed:,} removed)."
                ),
            }
        )

    # 2. Imported delivery outcomes (CI pass rate, PR merge rate, deployment failure rate)
    if ci_pass_rate_pct is not None and ci_known >= 3 and ci_pass_rate_pct < 80.0:
        highlights.append(
            {
                "id": "productivity_ci_pass_rate",
                "kind": "anomaly",
                "severity": "critical" if ci_pass_rate_pct < 60.0 else "warning",
                "title": "Low First-Pass CI Rate",
                "metric": f"{ci_pass_rate_pct:.1f}% ({ci_passed:,}/{ci_known:,})",
                "detail": (
                    f"Only {ci_passed:,} of {ci_known:,} PRs with CI status passed on their first check "
                    f"({total_imported_prs:,} imported PRs)."
                ),
                "action": "Tighten project test commands or repository instructions given to coding agents.",
            }
        )
    elif pr_merge_rate_pct is not None and total_settled >= 3:
        highlights.append(
            {
                "id": "productivity_delivery_merge_rate",
                "kind": "benchmark",
                "severity": "positive" if pr_merge_rate_pct >= 75.0 else ("warning" if pr_merge_rate_pct < 50.0 else "info"),
                "title": "PR Merge Rate",
                "metric": f"{pr_merge_rate_pct:.1f}% merged",
                "detail": (
                    f"{total_merged:,} of {total_settled:,} settled pull requests merged"
                    + (f" ({ci_pass_rate_pct:.1f}% first-pass CI)." if ci_pass_rate_pct is not None else ".")
                ),
                "action": "Review unmerged PR feedback to improve prompt templates."
                if pr_merge_rate_pct < 50.0
                else None,
            }
        )

    if deploy_failure_rate_pct is not None and fail_known >= 3 and deploy_failure_rate_pct >= 15.0:
        highlights.append(
            {
                "id": "productivity_deploy_failures",
                "kind": "anomaly",
                "severity": "critical" if deploy_failure_rate_pct >= 30.0 else "warning",
                "title": "Elevated Deployment Failure Rate",
                "metric": f"{deploy_failure_rate_pct:.1f}% ({failed_deploys:,}/{fail_known:,})",
                "detail": f"{failed_deploys:,} of {fail_known:,} deployments with recorded outcome failed.",
                "action": "Audit pre-merge checks and deployment verification for agent-authored changes.",
            }
        )

    # 3. Session depth & shallow-session share
    if total_sessions > 0:
        if short_session_pct >= 55.0 and total_sessions >= 5:
            highlights.append(
                {
                    "id": "productivity_shallow_sessions",
                    "kind": "opportunity",
                    "severity": "info",
                    "title": "High Share of 1–2 Turn Sessions",
                    "metric": f"{short_session_pct:.0f}% shallow",
                    "detail": (
                        f"{short_sessions:,} of {total_sessions:,} sessions finished within 2 turns "
                        f"(median {median_turns} turns, P90 {p90_turns} turns)."
                    ),
                    "action": "Route short Q&A sessions to lighter models to cut latency and token spend.",
                }
            )
        else:
            highlights.append(
                {
                    "id": "session_depth",
                    "kind": "benchmark",
                    "severity": "positive" if median_turns >= 5.0 else "info",
                    "title": "Session Depth",
                    "metric": f"{median_turns:g} median turns",
                    "detail": (
                        f"Across {total_sessions:,} recorded sessions, 90% finished within {p90_turns:g} turns "
                        f"(avg {avg_duration_min:g} min)."
                    ),
                }
            )

    # 4. Tool execution reliability
    if tool_events >= 10 and tool_success_rate_pct is not None and tool_success_rate_pct < 85.0:
        highlights.append(
            {
                "id": "productivity_tool_reliability",
                "kind": "outlier",
                "severity": "warning",
                "title": "Low Tool Execution Success",
                "metric": f"{tool_success_rate_pct:.1f}%",
                "detail": (
                    f"Only {successful_tools:,} of {tool_events:,} tool executions succeeded in this {days}-day window."
                ),
                "action": "Open MCP → Tool Latency & Error Hotspots to isolate failing tools.",
            }
        )

    # 5. Code churn / team output concentration
    if loc_added > 0 or loc_removed > 0:
        churn_ratio = (loc_removed / loc_added) if loc_added > 0 else None
        if churn_ratio is not None and churn_ratio >= 0.75 and (loc_added + loc_removed) >= 500:
            highlights.append(
                {
                    "id": "productivity_high_churn",
                    "kind": "trend",
                    "severity": "info",
                    "title": "High Refactor & Code Churn Ratio",
                    "metric": f"{churn_ratio:.2f}× removed/added",
                    "detail": (
                        f"Agents removed {loc_removed:,} lines alongside {loc_added:,} added "
                        f"(net {net_loc:+,} LOC), reflecting cleanup or refactoring work."
                    ),
                }
            )
        elif len(by_team) >= 2 and loc_added > 0:
            top_team = max(by_team, key=lambda t: int(t.get("loc_added", 0) or 0))
            top_share = round((int(top_team["loc_added"]) / loc_added) * 100.0, 1)
            if top_share >= 60.0:
                highlights.append(
                    {
                        "id": "productivity_team_concentration",
                        "kind": "benchmark",
                        "severity": "info",
                        "title": "Top Code-Output Team",
                        "metric": f"{top_team['team_name']} ({top_share:.0f}%)",
                        "detail": (
                            f"{top_team['team_name']} produced {top_share:.1f}% of reported lines added "
                            f"(+{int(top_team['loc_added']):,} LOC, {int(top_team.get('prs', 0) or 0):,} PRs)."
                        ),
                    }
                )

    if loc_added > 0 or loc_removed > 0:
        delivery_note = f" ({commits:,} commits, {prs:,} PRs)." if (commits > 0 or prs > 0) else "."
        headline = f"Net {net_loc:+,} LOC across {total_sessions:,} sessions{delivery_note}"
    elif total_sessions > 0:
        headline = f"{total_sessions:,} coding sessions (median {median_turns:g} turns) and {tool_events:,} tool executions."
    else:
        headline = f"{total_imported_prs:,} imported pull requests and {deployments:,} deployments recorded."

    return {
        "headline": headline,
        "highlights": highlights,
        "metrics": {
            "loc_trend_pct": loc_trend_pct,
            "pr_trend_pct": pr_trend_pct,
            "short_session_pct": short_session_pct,
            "multi_model_share_pct": multi_model_share_pct,
            "tool_success_rate_pct": tool_success_rate_pct,
            "pr_merge_rate_pct": pr_merge_rate_pct,
            "ci_pass_rate_pct": ci_pass_rate_pct,
            "deploy_failure_rate_pct": deploy_failure_rate_pct,
        },
    }
