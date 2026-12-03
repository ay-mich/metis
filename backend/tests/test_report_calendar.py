from datetime import UTC, date, datetime, timedelta

import pytest

from metis.analytics.repository import _resolve_date_window


def test_relative_report_includes_today_in_the_workspace(monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = datetime(2026, 11, 30, 21, 30, tzinfo=UTC)
            return instant.astimezone(tz)

    monkeypatch.setattr("metis.analytics.repository.datetime", FixedDateTime)
    local = _resolve_date_window(1, timezone="Australia/Sydney")
    assert local == (
        date(2026, 12, 1), date(2026, 12, 1),
        datetime(2026, 11, 30, 13, tzinfo=UTC), datetime(2026, 12, 1, 13, tzinfo=UTC), 1,
    )
    assert _resolve_date_window(1, timezone="UTC")[1] == date(2026, 11, 30)


@pytest.mark.parametrize(("day", "hours"), [(date(2026, 10, 4), 23), (date(2026, 4, 5), 25)])
def test_a_sydney_calendar_day_can_span_23_or_25_hours(day, hours):
    first, last, start, end, span = _resolve_date_window(1, day, day, "Australia/Sydney")
    assert first == last == day and span == 1
    assert end - start == timedelta(hours=hours)
