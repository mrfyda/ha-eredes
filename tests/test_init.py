"""Tests for E-REDES config entry migration."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eredes import async_migrate_entry
from custom_components.eredes.const import CONF_ACCESS_TOKEN, CONF_CPE, DOMAIN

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
