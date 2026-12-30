"""Tests for the E-REDES coordinator."""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eredes.const import CONF_ACCESS_TOKEN, CONF_CPE, DOMAIN
from custom_components.eredes.coordinator import (
    ERedesCoordinator,
    ERedesCoordinatorData,
)
from custom_components.eredes.eredes_api.models import (
    ConsumptionData,
    ConsumptionReading,
)
from custom_components.eredes.sensor import SENSOR_DESCRIPTIONS, ERedesSensor

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CPE = "PT0002000012345678AB"


def _jwt(**claims: object) -> str:
    def b64(data: dict) -> str:
        raw = json.dumps(data).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{b64({'typ': 'JWT', 'alg': 'HS256'})}.{b64(claims)}.signature"


def _entry(hass: HomeAssistant, token: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: token, CONF_CPE: CPE},
        unique_id=CPE,
        title=f"E-REDES ({CPE[-8:]})",
    )
    entry.add_to_hass(hass)
    return entry


def _mock_client(exp: int) -> MagicMock:
    client = MagicMock()
    client.token_claims.return_value = {"iss": "msauth-jwt", "exp": exp}
    return client


async def test_coordinator_has_no_polling_interval(hass: HomeAssistant) -> None:
    token = _jwt(exp=int(time.time()) + 3600)
    entry = _entry(hass, token)
    client = _mock_client(int(time.time()) + 3600)

    with patch(
        "custom_components.eredes.coordinator.ERedesClient", return_value=client
    ):
        coordinator = ERedesCoordinator(hass, entry)

    assert coordinator.update_interval is None


async def test_token_expired_uses_jwt_expiry(hass: HomeAssistant) -> None:
    token = _jwt(exp=int(time.time()) + 3600)
    entry = _entry(hass, token)
    now = int(time.time())

    with patch(
        "custom_components.eredes.coordinator.ERedesClient",
        return_value=_mock_client(now - 1),
    ):
        expired = ERedesCoordinator(hass, entry)

    with patch(
        "custom_components.eredes.coordinator.ERedesClient",
        return_value=_mock_client(now + 3600),
    ):
        valid = ERedesCoordinator(hass, entry)

    assert expired.token_expired is True
    assert valid.token_expired is False


async def test_last_data_is_persisted_and_restored(hass: HomeAssistant) -> None:
    """A restart with no fetch keeps the last successful sensor values."""
    token = _jwt(exp=int(time.time()) + 3600)
    entry = _entry(hass, token)
    reading = ConsumptionReading(
        timestamp=datetime(2026, 1, 5, 23, 45, tzinfo=UTC),
        value_wh=200.0,
    )
    consumption = ConsumptionData(
        cpe=CPE,
        readings=[reading],
        start_date=datetime(2026, 1, 5),
        end_date=datetime(2026, 1, 6),
    )
    client = _mock_client(int(time.time()) + 3600)
    client.get_consumption = AsyncMock(return_value=consumption)

    with patch(
        "custom_components.eredes.coordinator.ERedesClient", return_value=client
    ):
        coordinator = ERedesCoordinator(hass, entry)
        await coordinator.async_refresh()
        assert coordinator.data is not None
        original = coordinator.data

        restored = ERedesCoordinator(hass, entry)
        await restored.async_restore_last_data()

    assert restored.data is not None
    assert restored.data.today_kwh == original.today_kwh
    assert restored.data.current_power_w == original.current_power_w
    assert restored.data.data_day == original.data_day
    assert restored.data.last_update == original.last_update
    assert restored.data.last_reading is not None
    assert restored.data.last_reading.timestamp == reading.timestamp
    assert restored.data.last_reading.value_wh == reading.value_wh


async def test_energy_sensor_uses_data_day_for_last_reset(
    hass: HomeAssistant, freezer: Any
) -> None:
    """last_reset follows the data, not today's date."""
    freezer.move_to(datetime(2026, 1, 15, tzinfo=UTC))
    token = _jwt(exp=int(time.time()) + 3600)
    entry = _entry(hass, token)
    client = _mock_client(int(time.time()) + 3600)

    with patch(
        "custom_components.eredes.coordinator.ERedesClient", return_value=client
    ):
        coordinator = ERedesCoordinator(hass, entry)

    coordinator.data = ERedesCoordinatorData(
        consumption=None,
        today_kwh=12.5,
        current_power_w=800.0,
        last_reading=ConsumptionReading(
            timestamp=datetime(2026, 1, 5, 23, 45, tzinfo=UTC),
            value_wh=200.0,
        ),
        last_update=datetime(2026, 1, 6, 0, 0, tzinfo=UTC),
        data_day=date(2026, 1, 5),
    )
    energy = ERedesSensor(coordinator, SENSOR_DESCRIPTIONS[0])
    power = ERedesSensor(coordinator, SENSOR_DESCRIPTIONS[1])

    assert energy.last_reset == datetime(2026, 1, 5, tzinfo=UTC)
    assert energy.extra_state_attributes["data_date"] == "2026-01-05"
    assert power.last_reset is None
    assert power.extra_state_attributes["reading_timestamp"] == (
        "2026-01-05T23:45:00+00:00"
    )
