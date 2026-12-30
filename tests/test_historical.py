"""Tests for E-REDES historical statistics import."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.recorder.statistics import valid_statistic_id

from custom_components.eredes.eredes_api.exceptions import ERedesError
from custom_components.eredes.eredes_api.models import (
    ConsumptionData,
    ConsumptionReading,
)
from custom_components.eredes.historical import (
    _aggregate_to_hourly_statistics,
    _drop_incomplete_trailing_hour,
    async_import_historical_data,
    statistic_id,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CPE = "PT0002000012345678AB"


def _reading(hour: int, minute: int, value_wh: float) -> ConsumptionReading:
    """Build an aware-UTC 15-minute reading on 2026-01-01.

    The client converts Lisbon local time to UTC at parse time, so the
    aggregator only ever sees timezone-aware readings.
    """
    return ConsumptionReading(
        timestamp=datetime(2026, 1, 1, hour, minute, tzinfo=UTC),
        value_wh=value_wh,
    )


def test_statistic_id_is_valid_external_id() -> None:
    """The id must be a `source:object_id` external id (the import crash regression)."""
    stat_id = statistic_id(CPE)

    assert stat_id == "eredes:energy_345678ab"
    assert valid_statistic_id(stat_id)


def test_aggregate_buckets_by_utc_hour() -> None:
    """15-minute readings roll up into cumulative, top-of-hour UTC statistics."""
    readings = [
        _reading(0, 0, 250.0),
        _reading(0, 15, 250.0),
        _reading(0, 30, 250.0),
        _reading(0, 45, 250.0),  # hour 0 -> 1.0 kWh
        _reading(1, 0, 500.0),
        _reading(1, 30, 500.0),  # hour 1 -> 1.0 kWh
    ]

    stats = _aggregate_to_hourly_statistics(readings)

    assert [s["start"] for s in stats] == [
        datetime(2026, 1, 1, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 1, tzinfo=UTC),
    ]
    assert [s["state"] for s in stats] == [1.0, 1.0]
    assert [s["sum"] for s in stats] == [1.0, 2.0]  # cumulative


def test_aggregate_seeds_cumulative_sum() -> None:
    """A resume continues the running sum from the previous import."""
    readings = [_reading(0, 0, 1000.0), _reading(1, 0, 1000.0)]

    stats = _aggregate_to_hourly_statistics(readings, initial_sum=10.0)

    assert [s["sum"] for s in stats] == [11.0, 12.0]


def test_aggregate_skips_hours_at_or_before_cutoff() -> None:
    """Hours already imported (<= after) are dropped so they aren't re-counted."""
    readings = [_reading(0, 0, 1000.0), _reading(1, 0, 1000.0), _reading(2, 0, 1000.0)]
    after = datetime(2026, 1, 1, 1, tzinfo=UTC)

    stats = _aggregate_to_hourly_statistics(readings, initial_sum=5.0, after=after)

    # Only hour 2 survives; its sum continues from the seed.
    assert [s["start"] for s in stats] == [datetime(2026, 1, 1, 2, tzinfo=UTC)]
    assert stats[0]["sum"] == 6.0


def test_drop_incomplete_trailing_hour() -> None:
    """The newest hour is only saved once it has all four readings."""
    readings = [
        _reading(0, 0, 1000.0),
        _reading(0, 15, 1000.0),
        _reading(0, 30, 1000.0),
        _reading(0, 45, 1000.0),
        _reading(1, 0, 1000.0),
        _reading(1, 15, 1000.0),
        _reading(1, 30, 1000.0),
    ]

    kept = _drop_incomplete_trailing_hour(readings, None)

    assert {r.timestamp.hour for r in kept} == {0}
    assert len(kept) == 4


def test_drop_incomplete_trailing_hour_keeps_complete_hour() -> None:
    readings = [
        _reading(0, 0, 1000.0),
        _reading(0, 15, 1000.0),
        _reading(0, 30, 1000.0),
        _reading(0, 45, 1000.0),
    ]

    assert _drop_incomplete_trailing_hour(readings, None) == readings


async def test_import_stops_at_first_failed_chunk(hass: HomeAssistant) -> None:
    """A failed chunk ends the import; later chunks are not saved past the gap."""
    calls: list[tuple[datetime, datetime]] = []

    async def fetch(cpe: str, start: datetime, end: datetime) -> ConsumptionData:
        calls.append((start, end))
        if len(calls) == 2:
            raise ERedesError("chunk failed")
        hour = (start + timedelta(days=1)).replace(
            minute=0, second=0, microsecond=0, tzinfo=UTC
        )
        readings = [
            ConsumptionReading(
                timestamp=hour + timedelta(minutes=15 * i), value_wh=250.0
            )
            for i in range(4)
        ]
        return ConsumptionData(
            cpe=cpe, readings=readings, start_date=start, end_date=end
        )

    coordinator = MagicMock()
    coordinator.cpe = CPE
    coordinator.client.get_consumption = AsyncMock(side_effect=fetch)
    recorder = MagicMock()
    recorder.async_add_executor_job = AsyncMock(return_value={})

    with (
        patch(
            "custom_components.eredes.historical.get_instance",
            return_value=recorder,
        ),
        patch(
            "custom_components.eredes.historical.async_add_external_statistics"
        ) as add_stats,
    ):
        await async_import_historical_data(hass, coordinator)

    assert len(calls) == 2
    add_stats.assert_called_once()
    stats = add_stats.call_args.args[2]
    assert len(stats) == 1
    assert stats[0]["state"] == pytest.approx(1.0)
