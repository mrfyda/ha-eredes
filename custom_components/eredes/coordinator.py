"""DataUpdateCoordinator for E-REDES integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CPE,
    DOMAIN,
    STALE_DATA_DAYS,
    TOKEN_EXPIRY_MARGIN_SECONDS,
)
from .eredes_api import (
    ConsumptionData,
    ERedesAuthenticationError,
    ERedesClient,
    ERedesConnectionError,
    ERedesError,
)
from .eredes_api.models import ConsumptionReading

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


@dataclass
class ERedesCoordinatorData:
    """Data class for coordinator data."""

    consumption: ConsumptionData | None
    today_kwh: float
    current_power_w: float
    last_reading: ConsumptionReading | None
    last_update: datetime
    data_day: date | None


class ERedesCoordinator(DataUpdateCoordinator[ERedesCoordinatorData]):
    """Coordinator for fetching E-REDES data."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=None,
        )
        self.config_entry = entry
        self._cpe: str = entry.data[CONF_CPE]

        session = async_get_clientsession(hass)
        self._client = ERedesClient(session, str(entry.data[CONF_ACCESS_TOKEN]))
        self._token_rejected = False
        self._store = Store[dict[str, Any]](
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}.{entry.entry_id}",
        )

    @property
    def cpe(self) -> str:
        """Return the CPE code."""
        return self._cpe

    @property
    def client(self) -> ERedesClient:
        """Return the API client."""
        return self._client

    def update_access_token(self, access_token: str) -> None:
        """Update the access token in the client."""
        self._client.update_access_token(access_token)

    @property
    def token_expires_at(self) -> datetime | None:
        """Return the token expiry from the JWT, if it carries one."""
        claims = self._client.token_claims()
        if claims is None:
            return None
        exp = claims.get("exp")
        if not isinstance(exp, int | float):
            return None
        return datetime.fromtimestamp(exp, tz=UTC)

    @property
    def token_expired(self) -> bool:
        """Whether the token is expired locally (without calling E-REDES)."""
        expires = self.token_expires_at
        if expires is None:
            return False
        return expires <= dt_util.utcnow() + timedelta(
            seconds=TOKEN_EXPIRY_MARGIN_SECONDS
        )

    @property
    def token_rejected(self) -> bool:
        """Whether E-REDES rejected the token on the last fetch attempt."""
        return self._token_rejected

    @property
    def token_unusable(self) -> bool:
        """Whether the token is expired locally or rejected by E-REDES."""
        return self._token_rejected or self.token_expired

    @property
    def latest_reading_at(self) -> datetime | None:
        """Timestamp of the newest reading currently held."""
        if self.data is None or self.data.last_reading is None:
            return None
        return self.data.last_reading.timestamp

    @property
    def should_request_reauth(self) -> bool:
        """Prompt only when the token is unusable and the data is stale."""
        if not self.token_unusable:
            return False
        latest = self.latest_reading_at
        if latest is None:
            return True
        return dt_util.utcnow() - latest > timedelta(days=STALE_DATA_DAYS)

    async def async_restore_last_data(self) -> None:
        """Restore the last successful fetch from local storage."""
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            self.data = self._deserialize_data(raw)
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Could not restore stored E-REDES data", exc_info=True)

    @staticmethod
    def _serialize_data(data: ERedesCoordinatorData) -> dict[str, Any]:
        last_reading = data.last_reading
        return {
            "today_kwh": data.today_kwh,
            "current_power_w": data.current_power_w,
            "last_update": data.last_update.isoformat(),
            "data_day": data.data_day.isoformat() if data.data_day else None,
            "last_reading": (
                {
                    "timestamp": last_reading.timestamp.isoformat(),
                    "value_wh": last_reading.value_wh,
                }
                if last_reading
                else None
            ),
        }

    @staticmethod
    def _deserialize_data(raw: dict[str, Any]) -> ERedesCoordinatorData:
        raw_reading = raw.get("last_reading")
        last_reading = (
            ConsumptionReading(
                timestamp=datetime.fromisoformat(raw_reading["timestamp"]),
                value_wh=float(raw_reading["value_wh"]),
            )
            if raw_reading
            else None
        )
        raw_day = raw.get("data_day")
        return ERedesCoordinatorData(
            consumption=None,
            today_kwh=float(raw["today_kwh"]),
            current_power_w=float(raw["current_power_w"]),
            last_reading=last_reading,
            last_update=datetime.fromisoformat(raw["last_update"]),
            data_day=date.fromisoformat(raw_day) if raw_day else None,
        )

    async def _async_save_data(self, data: ERedesCoordinatorData) -> None:
        try:
            await self._store.async_save(self._serialize_data(data))
        except Exception:
            _LOGGER.exception("Failed to store last E-REDES data")

    async def _async_update_data(self) -> ERedesCoordinatorData:
        """Fetch data from E-REDES."""
        try:
            # Fetch yesterday's data (E-REDES data is delayed ~24h)
            now = datetime.now()
            today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            yesterday_start = today_start - timedelta(days=1)

            consumption = await self._client.get_consumption(
                self._cpe,
                yesterday_start,
                today_start,
            )

            # Sum yesterday's consumption
            today_kwh = consumption.total_kwh

            # Get the most recent reading for current power estimate
            last_reading = consumption.readings[-1] if consumption.readings else None

            # Convert 15-min energy to power (W)
            current_power_w = 0.0
            if last_reading:
                current_power_w = last_reading.value_kwh * 4 * 1000

            _LOGGER.debug(
                "Fetched %d readings, today: %.3f kWh, power: %.0f W",
                len(consumption.readings),
                today_kwh,
                current_power_w,
            )

            data = ERedesCoordinatorData(
                consumption=consumption,
                today_kwh=today_kwh,
                current_power_w=current_power_w,
                last_reading=last_reading,
                last_update=now,
                data_day=yesterday_start.date(),
            )
            self._token_rejected = False
            await self._async_save_data(data)
            return data

        except ERedesAuthenticationError as err:
            self._token_rejected = True
            if self.should_request_reauth or self.data is None:
                raise ConfigEntryAuthFailed(
                    "Authentication failed - please update your access token"
                ) from err
            _LOGGER.warning(
                "E-REDES rejected the access token; keeping stored data until "
                "it is more than %s days old",
                STALE_DATA_DAYS,
            )
            return self.data
        except ERedesConnectionError as err:
            raise UpdateFailed(f"Error communicating with E-REDES: {err}") from err
        except ERedesError as err:
            raise UpdateFailed(f"Error fetching data: {err}") from err
