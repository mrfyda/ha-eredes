"""Tests for E-REDES API models."""

from datetime import UTC, date, datetime

import pytest

from custom_components.eredes.eredes_api.models import (
    LISBON,
    ConsumptionData,
    ConsumptionReading,
)


class TestConsumptionReading:
    """Tests for ConsumptionReading model."""

    def test_value_kwh(self) -> None:
        """Test conversion from Wh to kWh."""
        reading = ConsumptionReading(
            timestamp=datetime.now(),
            value_wh=1500.0,
        )
        assert reading.value_kwh == 1.5

    def test_value_kwh_zero(self) -> None:
        """Test zero value."""
        reading = ConsumptionReading(
            timestamp=datetime.now(),
            value_wh=0.0,
        )
        assert reading.value_kwh == 0.0


class TestConsumptionData:
    """Tests for ConsumptionData model."""

    def test_total_kwh(self) -> None:
        """Test total consumption calculation."""
        readings = [
            ConsumptionReading(
                timestamp=datetime(2024, 1, 1, i),
                value_wh=1000.0,
            )
            for i in range(4)
        ]
        data = ConsumptionData(
            cpe="PT0001234567890",
            readings=readings,
            start_date=datetime(2024, 1, 1),
            end_date=datetime(2024, 1, 2),
        )
        assert data.total_kwh == 4.0

    def test_total_kwh_empty(self) -> None:
        """Test total with no readings."""
        data = ConsumptionData(
            cpe="PT0001234567890",
            readings=[],
            start_date=datetime(2024, 1, 1),
            end_date=datetime(2024, 1, 2),
        )
        assert data.total_kwh == 0.0

    def test_get_readings_for_date(self) -> None:
        """Test filtering readings by date."""
        target_date = datetime(2024, 1, 15)
        other_date = datetime(2024, 1, 16)

        readings = [
            ConsumptionReading(
                timestamp=target_date.replace(hour=10),
                value_wh=500.0,
            ),
            ConsumptionReading(
                timestamp=target_date.replace(hour=11),
                value_wh=600.0,
            ),
            ConsumptionReading(
                timestamp=other_date.replace(hour=10),
                value_wh=700.0,
            ),
        ]

        data = ConsumptionData(
            cpe="PT0001234567890",
            readings=readings,
            start_date=target_date,
            end_date=other_date,
        )

        filtered = data.get_readings_for_date(target_date)
        assert len(filtered) == 2
        assert all(r.timestamp.date() == target_date.date() for r in filtered)

    def test_get_readings_for_date_summer_uses_lisbon_day_boundaries(self) -> None:
        """WEST (UTC+1) readings at 00:00-00:45 Lisbon sit on the prior UTC date.

        Filtering by Europe/Lisbon date keeps 2026-08-06 00:00 Lisbon
        (2026-08-05 23:00Z) and excludes 2026-08-07 00:00 Lisbon
        (2026-08-06 23:00Z).
        """
        readings = [
            # 2026-08-05 23:45 Lisbon (excluded)
            ConsumptionReading(datetime(2026, 8, 5, 22, 45, tzinfo=UTC), 100.0),
            # 2026-08-06 00:00 Lisbon (included)
            ConsumptionReading(datetime(2026, 8, 5, 23, 0, tzinfo=UTC), 200.0),
            # 2026-08-06 12:00 Lisbon (included)
            ConsumptionReading(datetime(2026, 8, 6, 11, 0, tzinfo=UTC), 300.0),
            # 2026-08-06 23:45 Lisbon (included)
            ConsumptionReading(datetime(2026, 8, 6, 22, 45, tzinfo=UTC), 400.0),
            # 2026-08-07 00:00 Lisbon (excluded)
            ConsumptionReading(datetime(2026, 8, 6, 23, 0, tzinfo=UTC), 500.0),
        ]
        data = ConsumptionData(
            cpe="PT0001234567890",
            readings=readings,
            start_date=datetime(2026, 8, 6),
            end_date=datetime(2026, 8, 7),
        )

        filtered = data.get_readings_for_date(date(2026, 8, 6))
        assert [r.value_wh for r in filtered] == [200.0, 300.0, 400.0]

        # Also accepts an aware datetime on that Lisbon day (even when UTC date differs)
        aware_lisbon_midnight = datetime(2026, 8, 5, 23, 30, tzinfo=UTC)
        assert aware_lisbon_midnight.astimezone(LISBON).date() == date(2026, 8, 6)
        assert data.get_readings_for_date(aware_lisbon_midnight) == filtered

    def test_get_readings_for_date_dst_fall_back_keeps_all_100_intervals(self) -> None:
        """2025-10-26 (fall-back) keeps both copies of 01:00-01:45 Lisbon."""
        readings = [
            # 2025-10-25 23:45 WEST -> 22:45Z (prior day)
            ConsumptionReading(datetime(2025, 10, 25, 22, 45, tzinfo=UTC), 10.0),
            # 2025-10-26 00:00 WEST -> 23:00Z
            ConsumptionReading(datetime(2025, 10, 25, 23, 0, tzinfo=UTC), 20.0),
            # 2025-10-26 01:00 WEST (fold=0) -> 00:00Z
            ConsumptionReading(datetime(2025, 10, 26, 0, 0, tzinfo=UTC), 30.0),
            # 2025-10-26 01:00 WET (fold=1) -> 01:00Z
            ConsumptionReading(datetime(2025, 10, 26, 1, 0, tzinfo=UTC), 40.0),
            # 2025-10-26 23:45 WET -> 23:45Z
            ConsumptionReading(datetime(2025, 10, 26, 23, 45, tzinfo=UTC), 50.0),
            # 2025-10-27 00:00 WET -> 00:00Z (next day)
            ConsumptionReading(datetime(2025, 10, 27, 0, 0, tzinfo=UTC), 60.0),
        ]
        data = ConsumptionData(
            cpe="PT0001234567890",
            readings=readings,
            start_date=datetime(2025, 10, 26),
            end_date=datetime(2025, 10, 27),
        )

        filtered = data.get_readings_for_date(date(2025, 10, 26))
        assert [r.value_wh for r in filtered] == [20.0, 30.0, 40.0, 50.0]
        assert sum(r.value_kwh for r in filtered) == pytest.approx(0.14)
