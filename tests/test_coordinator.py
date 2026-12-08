"""Tests for E-REDES coordinator and sensor date-filtering behaviour."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eredes.const import (
    CONF_ACCESS_TOKEN,
    CONF_CPE,
    DOMAIN,
    SENSOR_ENERGY,
    SENSOR_POWER,
)
from custom_components.eredes.coordinator import ERedesCoordinator
from custom_components.eredes.eredes_api.models import (
    LISBON,
    ConsumptionData,
    ConsumptionReading,
)
from custom_components.eredes.sensor import SENSOR_DESCRIPTIONS, ERedesSensor

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CPE = "PT0002000012345678AB"
TOKEN = "eyJ.mock.jwt"


def _make_coordinator(hass: HomeAssistant) -> ERedesCoordinator:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_ACCESS_TOKEN: TOKEN, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)
    return ERedesCoordinator(hass, entry)


def _patch_coordinator_now(fixed_now: datetime):
    """Patch ``datetime.now`` inside ``coordinator.py`` to return ``fixed_now``."""

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return fixed_now.astimezone(tz) if tz is not None else fixed_now

    return patch("custom_components.eredes.coordinator.datetime", _FixedDatetime)


async def test_yesterday_energy_excludes_todays_readings(hass: HomeAssistant) -> None:
    """Issue #34: readings spilling into today must not inflate yesterday's total.

    Reproduces the reporter's exact scenario from 2026-12-07 ~16:17:
    - 2026-12-06 readings sum to 3.903 kWh
    - 2026-12-07 00:00..02:45 readings sum to 0.519 kWh
    - Daily Energy must report 3.903 kWh, not 4.422 kWh.
    """
    coordinator = _make_coordinator(hass)

    dec6_readings = [
        ConsumptionReading(
            timestamp=(
                datetime(2026, 12, 6, 0, 0, tzinfo=UTC) + timedelta(minutes=15 * i)
            ),
            value_wh=3903.0 / 96,
        )
        for i in range(96)
    ]
    dec7_readings = [
        ConsumptionReading(
            timestamp=(
                datetime(2026, 12, 7, 0, 0, tzinfo=UTC) + timedelta(minutes=15 * i)
            ),
            value_wh=519.0 / 12,
        )
        for i in range(12)  # 00:00 through 02:45
    ]

    mock_data = ConsumptionData(
        cpe=CPE,
        readings=dec6_readings + dec7_readings,
        start_date=datetime(2026, 12, 6, 0, 0),
        end_date=datetime(2026, 12, 7, 0, 0),
    )

    fixed_now = datetime(2026, 12, 7, 16, 17, tzinfo=LISBON)
    with (
        _patch_coordinator_now(fixed_now),
        patch.object(
            coordinator.client,
            "get_consumption",
            AsyncMock(return_value=mock_data),
        ) as mock_get,
    ):
        data = await coordinator._async_update_data()

    mock_get.assert_awaited_once_with(
        CPE,
        datetime(2026, 12, 6, 0, 0),
        datetime(2026, 12, 7, 0, 0),
    )
    assert data.today_kwh == pytest.approx(3.903)
    # Power sensor still uses the latest available reading (02:45 on Dec 7).
    assert data.last_reading == dec7_readings[-1]
    assert data.current_power_w == pytest.approx((519.0 / 12 / 1000) * 4 * 1000)


async def test_summer_west_uses_lisbon_calendar_day(hass: HomeAssistant) -> None:
    """In WEST (UTC+1), 00:30 Lisbon is still the previous day in UTC.

    At 2026-08-07 00:30 Lisbon (2026-08-06 23:30 UTC):
    - Yesterday in Lisbon is 2026-08-06.
    - 2026-08-06 00:00 Lisbon (2026-08-05 23:00 UTC) must be included.
    - 2026-08-07 00:00 Lisbon (2026-08-06 23:00 UTC) must be excluded.
    """
    coordinator = _make_coordinator(hass)

    readings = [
        # 2026-08-05 23:45 Lisbon (day before yesterday — excluded)
        ConsumptionReading(datetime(2026, 8, 5, 22, 45, tzinfo=UTC), 100.0),
        # 2026-08-06 00:00 Lisbon (yesterday — included)
        ConsumptionReading(datetime(2026, 8, 5, 23, 0, tzinfo=UTC), 250.0),
        # 2026-08-06 14:30 Lisbon (yesterday — included)
        ConsumptionReading(datetime(2026, 8, 6, 13, 30, tzinfo=UTC), 750.0),
        # 2026-08-06 23:45 Lisbon (yesterday — included)
        ConsumptionReading(datetime(2026, 8, 6, 22, 45, tzinfo=UTC), 500.0),
        # 2026-08-07 00:00 Lisbon (today — excluded)
        ConsumptionReading(datetime(2026, 8, 6, 23, 0, tzinfo=UTC), 900.0),
    ]
    mock_data = ConsumptionData(
        cpe=CPE,
        readings=readings,
        start_date=datetime(2026, 8, 6, 0, 0),
        end_date=datetime(2026, 8, 7, 0, 0),
    )

    fixed_now = datetime(2026, 8, 6, 23, 30, tzinfo=UTC)  # 2026-08-07 00:30 WEST
    with (
        _patch_coordinator_now(fixed_now),
        patch.object(
            coordinator.client,
            "get_consumption",
            AsyncMock(return_value=mock_data),
        ) as mock_get,
    ):
        data = await coordinator._async_update_data()

    mock_get.assert_awaited_once_with(
        CPE,
        datetime(2026, 8, 6, 0, 0),
        datetime(2026, 8, 7, 0, 0),
    )
    assert data.today_kwh == pytest.approx(1.5)


async def test_spring_forward_day_sums_all_92_intervals(hass: HomeAssistant) -> None:
    """2026-03-29 (spring forward) sums all 92 intervals without leaking Mar 30."""
    coordinator = _make_coordinator(hass)

    # 00:00..00:45 WET (4 readings = 00:00Z..00:45Z) +
    # 02:00..23:45 WEST (88 readings = 01:00Z..22:45Z) = 92 contiguous UTC slots.
    mar29_readings = [
        ConsumptionReading(
            timestamp=(
                datetime(2026, 3, 29, 0, 0, tzinfo=UTC) + timedelta(minutes=15 * i)
            ),
            value_wh=100.0,
        )
        for i in range(92)
    ]
    # 2026-03-30 00:00 WEST = 2026-03-29 23:00Z (must be excluded)
    mar30_reading = ConsumptionReading(
        timestamp=datetime(2026, 3, 29, 23, 0, tzinfo=UTC),
        value_wh=999.0,
    )
    mock_data = ConsumptionData(
        cpe=CPE,
        readings=[*mar29_readings, mar30_reading],
        start_date=datetime(2026, 3, 29, 0, 0),
        end_date=datetime(2026, 3, 30, 0, 0),
    )

    fixed_now = datetime(2026, 3, 30, 12, 0, tzinfo=LISBON)
    with (
        _patch_coordinator_now(fixed_now),
        patch.object(
            coordinator.client,
            "get_consumption",
            AsyncMock(return_value=mock_data),
        ),
    ):
        data = await coordinator._async_update_data()

    assert data.today_kwh == pytest.approx(9.2)


async def test_sensor_last_reset_uses_lisbon_midnight(hass: HomeAssistant) -> None:
    """Energy sensor last_reset is start of yesterday in Europe/Lisbon."""
    coordinator = _make_coordinator(hass)
    fixed_now = datetime(2026, 8, 6, 23, 30, tzinfo=UTC)  # 2026-08-07 00:30 WEST
    mock_data = ConsumptionData(
        cpe=CPE,
        readings=[],
        start_date=datetime(2026, 8, 6, 0, 0),
        end_date=datetime(2026, 8, 7, 0, 0),
    )
    with (
        _patch_coordinator_now(fixed_now),
        patch.object(
            coordinator.client,
            "get_consumption",
            AsyncMock(return_value=mock_data),
        ),
    ):
        coordinator.data = await coordinator._async_update_data()

    energy_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == SENSOR_ENERGY)
    power_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == SENSOR_POWER)

    energy_sensor = ERedesSensor(coordinator, energy_desc)
    power_sensor = ERedesSensor(coordinator, power_desc)

    assert energy_sensor.last_reset == datetime(2026, 8, 6, 0, 0, tzinfo=LISBON)
    assert power_sensor.last_reset is None
