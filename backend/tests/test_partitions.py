from __future__ import annotations

from datetime import date

from metis.db import month_bounds, target_partition_months


def test_month_bounds_handles_december_rollover() -> None:
    start, end = month_bounds(2026, 12)
    assert start == date(2026, 12, 1)
    assert end == date(2027, 1, 1)


def test_target_partition_months_two_months_ahead() -> None:
    months = target_partition_months(reference=date(2026, 11, 27), months_behind=1, months_ahead=2)
    assert months == [
        (2026, 10),
        (2026, 11),
        (2026, 12),
        (2027, 1),
    ]
