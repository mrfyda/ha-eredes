"""Tests for E-REDES config entry migration."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.eredes import async_migrate_entry
from custom_components.eredes.const import CONF_ACCESS_TOKEN, CONF_CPE, DOMAIN
from custom_components.eredes.eredes_api.exceptions import ERedesAuthenticationError
from custom_components.eredes.eredes_api.models import ConsumptionData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CPE = "PT0002000012345678AB"
TOKEN = "eyJ.mock.jwt"


@pytest.mark.parametrize("legacy_key", ["session_cookie", "aat_token"])
async def test_migrate_v1_legacy_token_key(
    hass: HomeAssistant, legacy_key: str
) -> None:
    """A v1 entry's legacy token key is moved to access_token and bumped to v2."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={legacy_key: TOKEN, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is True

    assert entry.version == 2
    assert entry.data[CONF_ACCESS_TOKEN] == TOKEN
    assert entry.data[CONF_CPE] == CPE
    assert legacy_key not in entry.data


async def test_migrate_v2_is_noop(hass: HomeAssistant) -> None:
    """A current (v2) entry is left untouched."""
    data = {CONF_ACCESS_TOKEN: TOKEN, CONF_CPE: CPE}
    entry = MockConfigEntry(domain=DOMAIN, version=2, data=data, unique_id=CPE)
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is True

    assert entry.version == 2
    assert dict(entry.data) == data


async def test_migrate_from_future_version_fails(hass: HomeAssistant) -> None:
    """A downgrade from a future version is refused."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={CONF_ACCESS_TOKEN: TOKEN, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry) is False


async def test_unload_cancels_historical_import(hass: HomeAssistant) -> None:
    """A reload/unload cancels an in-flight historical import."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: TOKEN, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_import(_hass: HomeAssistant, _coordinator: object) -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    class FakeCoordinator:
        token_expired = False
        token_unusable = False
        should_request_reauth = False

        def __init__(self, _hass: HomeAssistant, _entry: object) -> None:
            self.cpe = CPE
            self.client = MagicMock()

        async def async_restore_last_data(self) -> None:
            return None

        async def async_config_entry_first_refresh(self) -> None:
            return None

    with (
        patch("custom_components.eredes.ERedesCoordinator", FakeCoordinator),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.eredes.historical.async_import_historical_data",
            side_effect=slow_import,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await started.wait()
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert cancelled.is_set()


async def test_setup_with_expired_token_skips_eredes_calls(
    hass: HomeAssistant,
) -> None:
    """An expired token at startup loads the entry without network calls."""
    claims = {"iss": "msauth-jwt", "exp": int(time.time()) - 3600}

    def b64(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    token = f"{b64({'alg': 'HS256'})}.{b64(claims)}.sig"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: token, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    client = MagicMock()
    client.token_claims.return_value = claims
    client.get_consumption = AsyncMock()

    with (
        patch(
            "custom_components.eredes.coordinator.ERedesClient",
            return_value=client,
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.eredes.historical.async_import_historical_data",
            AsyncMock(),
        ) as import_history,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    client.get_consumption.assert_not_awaited()
    import_history.assert_not_awaited()


def _expired_token() -> str:
    claims = {"iss": "msauth-jwt", "exp": int(time.time()) - 3600}

    def b64(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{b64({'alg': 'HS256'})}.{b64(claims)}.sig"


async def test_setup_with_expired_token_without_data_starts_reauth(
    hass: HomeAssistant,
) -> None:
    """If no data was ever imported, prompt as soon as the token is unusable."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: _expired_token(), CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    client = MagicMock()
    client.token_claims.return_value = {
        "iss": "msauth-jwt",
        "exp": int(time.time()) - 3600,
    }

    with (
        patch(
            "custom_components.eredes.coordinator.ERedesClient",
            return_value=client,
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(flow["context"].get("source") == "reauth" for flow in flows)


async def test_fresh_stored_data_does_not_prompt_until_daily_check_stales(
    hass: HomeAssistant, hass_storage: dict, freezer: object
) -> None:
    """Fresh data suppresses reauth; the daily check prompts once it stales."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: _expired_token(), CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    now = datetime.now(UTC)
    reading_at = now - timedelta(days=1)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {
            "today_kwh": 5.0,
            "current_power_w": 400.0,
            "last_update": now.isoformat(),
            "data_day": reading_at.date().isoformat(),
            "last_reading": {
                "timestamp": reading_at.isoformat(),
                "value_wh": 100.0,
            },
        },
    }
    client = MagicMock()
    client.token_claims.return_value = {
        "iss": "msauth-jwt",
        "exp": int(time.time()) - 3600,
    }

    with (
        patch(
            "custom_components.eredes.coordinator.ERedesClient",
            return_value=client,
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert not any(
            flow["context"].get("source") == "reauth"
            for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        )

        # Advance past the 7-day threshold and let the daily check run.
        freezer.tick(timedelta(days=8))
        async_fire_time_changed(hass, datetime.now(UTC))
        await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(flow["context"].get("source") == "reauth" for flow in flows)


def _fresh_token() -> str:
    claims = {"iss": "msauth-jwt", "exp": int(time.time()) + 3600}

    def b64(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{b64({'alg': 'HS256'})}.{b64(claims)}.sig"


async def test_reauth_clears_prompt_after_renewal(hass: HomeAssistant) -> None:
    """Completing reauth reloads and clears the active reauth flow."""
    expired = _expired_token()
    fresh = _fresh_token()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: expired, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    def make_client(_session: object, token: str) -> MagicMock:
        client = MagicMock()
        claims = (
            {"iss": "msauth-jwt", "exp": int(time.time()) - 3600}
            if token == expired
            else {"iss": "msauth-jwt", "exp": int(time.time()) + 3600}
        )
        client.token_claims.return_value = claims
        client.check_token = AsyncMock()
        client.get_consumption = AsyncMock(
            return_value=ConsumptionData(
                cpe=CPE,
                readings=[],
                start_date=datetime.now(),
                end_date=datetime.now(),
            )
        )
        return client

    with (
        patch(
            "custom_components.eredes.coordinator.ERedesClient",
            side_effect=make_client,
        ),
        patch(
            "custom_components.eredes.config_flow.ERedesClient",
            side_effect=make_client,
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.eredes.historical.async_import_historical_data",
            AsyncMock(),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        flow_id = next(
            flow["flow_id"]
            for flow in flows
            if flow["context"].get("source") == "reauth"
        )
        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_ACCESS_TOKEN: fresh}
        )
        assert result["reason"] == "reauth_successful"
        await hass.async_block_till_done()

    assert entry.data[CONF_ACCESS_TOKEN] == fresh
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_rejected_token_with_fresh_data_skips_import_and_reauth(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    """A rejected token with fresh stored data keeps serving and does not prompt."""
    fresh_token = _fresh_token()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: fresh_token, CONF_CPE: CPE},
        unique_id=CPE,
    )
    entry.add_to_hass(hass)

    now = datetime.now(UTC)
    reading_at = now - timedelta(days=1)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {
            "today_kwh": 5.0,
            "current_power_w": 400.0,
            "last_update": now.isoformat(),
            "data_day": reading_at.date().isoformat(),
            "last_reading": {
                "timestamp": reading_at.isoformat(),
                "value_wh": 100.0,
            },
        },
    }
    client = MagicMock()
    client.token_claims.return_value = {
        "iss": "msauth-jwt",
        "exp": int(time.time()) + 3600,
    }
    client.get_consumption = AsyncMock(
        side_effect=ERedesAuthenticationError("rejected")
    )

    with (
        patch(
            "custom_components.eredes.coordinator.ERedesClient",
            return_value=client,
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(return_value=True),
        ),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.eredes.historical.async_import_historical_data",
            AsyncMock(),
        ) as import_history,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    import_history.assert_not_awaited()
    assert not any(
        flow["context"].get("source") == "reauth"
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    )


async def test_sensor_platform_restores_stored_values_with_expired_token(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    """The real sensor platform exposes restored data when the token is dead."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ACCESS_TOKEN: _expired_token(), CONF_CPE: CPE},
        unique_id=CPE,
        title=f"E-REDES ({CPE[-8:]})",
    )
    entry.add_to_hass(hass)

    now = datetime.now(UTC)
    reading_at = now - timedelta(days=1)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {
            "today_kwh": 5.0,
            "current_power_w": 400.0,
            "last_update": now.isoformat(),
            "data_day": reading_at.date().isoformat(),
            "last_reading": {
                "timestamp": reading_at.isoformat(),
                "value_wh": 100.0,
            },
        },
    }
    client = MagicMock()
    client.token_claims.return_value = {
        "iss": "msauth-jwt",
        "exp": int(time.time()) - 3600,
    }

    with patch(
        "custom_components.eredes.coordinator.ERedesClient",
        return_value=client,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    states = [
        s for s in hass.states.async_all("sensor") if s.attributes.get("cpe") == CPE
    ]
    by_name = {s.attributes.get("friendly_name"): s for s in states}
    energy = by_name[f"E-REDES Meter {CPE[-8:]} Daily Energy"]
    power = by_name[f"E-REDES Meter {CPE[-8:]} Power"]

    assert float(energy.state) == 5.0
    assert energy.attributes["data_date"] == reading_at.date().isoformat()
    assert (
        energy.attributes["last_reset"]
        == f"{reading_at.date().isoformat()}T00:00:00+00:00"
    )
    assert float(power.state) == 400.0
    assert power.attributes["reading_timestamp"] == reading_at.isoformat()
