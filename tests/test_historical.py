"""Tests for E-REDES historical statistics import."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    list_statistic_ids,
    valid_statistic_id,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.eredes.const import DOMAIN
from custom_components.eredes.eredes_api.models import (
    ConsumptionData,
    ConsumptionReading,
)
from custom_components.eredes.historical import (
    _aggregate_to_hourly_statistics,
    async_import_historical_data,
    statistic_id,
)

if TYPE_CHECKING:
    from homeassistant.components.recorder import Recorder
    from homeassistant.core import HomeAssistant

CPE = "PT0002000012345678AB"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock: Recorder, enable_custom_integrations: None
) -> None:
    """Override the conftest fixture: the recorder must be set up before ``hass``."""


def _coordinator(readings: list[ConsumptionReading]) -> MagicMock:
    """Build a coordinator whose client returns ``readings`` for every request."""
    coordinator = MagicMock(cpe=CPE)
    coordinator.client.get_consumption = AsyncMock(
        return_value=ConsumptionData(
            cpe=CPE,
            readings=readings,
            start_date=datetime(2026, 1, 1, tzinfo=UTC),
            end_date=datetime(2026, 1, 2, tzinfo=UTC),
        )
    )
    return coordinator


async def _statistic_metadata(hass: HomeAssistant) -> dict:
    """Return the CPE's statistic as the Energy Dashboard picker receives it."""
    await async_wait_recording_done(hass)
    [metadata] = await get_instance(hass).async_add_executor_job(
        list_statistic_ids, hass, {statistic_id(CPE)}
    )
    return metadata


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


async def test_import_is_offered_by_energy_dashboard(hass: HomeAssistant) -> None:
    """The Energy Dashboard picker only lists statistics whose unit_class is energy."""
    await async_import_historical_data(hass, _coordinator([_reading(0, 0, 1000.0)]))

    metadata = await _statistic_metadata(hass)
    assert metadata["unit_class"] == "energy"
    assert metadata["statistics_unit_of_measurement"] == "kWh"


async def test_metadata_is_refreshed_without_new_readings(hass: HomeAssistant) -> None:
    """Existing installs get corrected metadata even when E-REDES has nothing new."""
    last_hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(
        days=1
    )
    async_add_external_statistics(
        hass,
        StatisticMetaData(
            has_mean=False,
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
            name="E-REDES Energy (345678AB)",
            source=DOMAIN,
            statistic_id=statistic_id(CPE),
            unit_class=None,
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        ),
        [StatisticData(start=last_hour, state=1.0, sum=42.0)],
    )
    assert (await _statistic_metadata(hass))["unit_class"] is None

    await async_import_historical_data(hass, _coordinator([]))

    assert (await _statistic_metadata(hass))["unit_class"] == "energy"
    last = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id(CPE), True, {"sum"}
    )
    assert last[statistic_id(CPE)][0]["start"] == last_hour.timestamp()
    assert last[statistic_id(CPE)][0]["sum"] == 42.0
