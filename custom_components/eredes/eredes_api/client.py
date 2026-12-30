"""E-REDES API client."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import aiohttp

from .exceptions import ERedesAuthenticationError, ERedesConnectionError, ERedesError
from .models import ConsumptionData, ConsumptionReading

if TYPE_CHECKING:
    from aiohttp import ClientSession

_LOGGER = logging.getLogger(__name__)

# E-Redes answers a rejected token at once (401) but takes up to a minute or
# more before answering an accepted one, so this is enough to tell them apart.
TOKEN_CHECK_TIMEOUT_SECONDS = 5

BASE_URL = "https://balcaodigital.e-redes.pt"
API_URL = f"{BASE_URL}/ms/reading/data-usage/edm/get"

# Load-curve timestamps are Lisbon wall-clock time despite their ``Z`` suffix.
LISBON = ZoneInfo("Europe/Lisbon")


def _to_utc_series(timestamps: list[datetime]) -> list[datetime]:
    """Convert naive Europe/Lisbon wall-clock timestamps to aware UTC.

    E-REDES labels load-curve timestamps with a ``Z`` but reports local Lisbon
    time (see CONTEXT.md → Load curve), so the UTC offset changes across DST.

    The autumn transition repeats one wall-clock hour, and the API returns both
    copies. The first occurrence of a repeated value is read as the
    pre-transition (WEST, UTC+1) reading and the second as post-transition
    (WET, UTC+0) — correct as long as the series arrives in chronological
    order, which is the only ordering that makes the duplicates meaningful.
    Without this, both copies collapse onto the same instant and one hour of
    consumption is double-counted into the other.

    The spring transition needs no handling: the skipped hour simply has no
    readings, leaving a gap that closes naturally in UTC.
    """
    seen: set[datetime] = set()
    utc_timestamps: list[datetime] = []
    for naive in timestamps:
        local = naive.replace(tzinfo=LISBON, fold=1 if naive in seen else 0)
        seen.add(naive)
        utc_timestamps.append(local.astimezone(UTC))
    return utc_timestamps


class ERedesClient:
    """Client for interacting with the E-REDES API."""

    def __init__(
        self,
        session: ClientSession,
        access_token: str,
    ) -> None:
        """Initialize the E-REDES client with an access token.

        Args:
            session: aiohttp ClientSession
            access_token: The pasted authentication value. Any of these
                shapes are accepted and treated identically:
                - a bare ``aat`` token value (``eyJ...``)
                - a prefixed pair (``aat=eyJ...``)
                - a full Cookie header
                  (``PHPSESSID=xxx; aat=xxx; SimpleSAML=xxx``)
        """
        self._session = session
        self._apply_access_token(access_token)

    def _apply_access_token(self, access_token: str) -> None:
        """Normalize the pasted value and derive the cookies, token and header."""
        self._cookies = self._normalize_cookies(access_token)
        self._aat_token = self._cookies.get("aat", "")
        self._cookie_header = self._build_cookie_header(self._cookies)

    def _normalize_cookies(self, access_token: str) -> dict[str, str]:
        """Normalize a pasted authentication value into a cookies dict.

        The input is trimmed and parsed as a Cookie header. A bare token value
        contains no ``key=value`` pair, so parsing yields no ``aat`` key; in
        that case the whole trimmed input is treated as the ``aat`` token.
        """
        stripped = access_token.strip()
        cookies = self._parse_cookies(stripped)
        if "aat" not in cookies:
            bare = stripped.rstrip(";").strip()
            if bare:
                cookies["aat"] = bare
        return cookies

    def _parse_cookies(self, cookie_string: str) -> dict[str, str]:
        """Parse a cookie string into a dictionary."""
        cookies: dict[str, str] = {}
        simple_cookie = SimpleCookie()
        simple_cookie.load(cookie_string)
        for key, morsel in simple_cookie.items():
            cookies[key] = morsel.value
        return cookies

    @staticmethod
    def _build_cookie_header(cookies: dict[str, str]) -> str:
        """Serialize a cookies dict into a Cookie request header."""
        return "; ".join(f"{k}={v}" for k, v in cookies.items())

    @staticmethod
    def _consumption_payload(cpe: str, start: str, end: str) -> dict[str, Any]:
        """Build the body of a consumption request (15-minute readings)."""
        return {
            "cpe": cpe,
            "request_type": "3",  # 15-minute interval readings
            "start_date": start,
            "end_date": end,
            "wait": True,
            "formatted": False,
            "nif_requester": None,
            "serial_number": "",
            "nif": None,
        }

    async def check_token(
        self, cpe: str, timeout: float = TOKEN_CHECK_TIMEOUT_SECONDS
    ) -> None:
        """Ask E-Redes whether it accepts the token, within ``timeout`` seconds.

        Sends a consumption request with a reversed date range, so there is no
        data to fetch. E-Redes rejects a bad token immediately (401/403); for
        an accepted token it goes on to its data backend, which can take over a
        minute, so no answer within ``timeout`` means the token was accepted.
        A 4xx other than 401/403 also counts as accepted: it means the request
        got past authentication and the parameters were rejected, and failing
        here would refuse a token that works.

        Raises:
            ERedesAuthenticationError: E-Redes rejected the token.
            ERedesConnectionError: E-Redes could not be reached or failed.
        """
        payload = self._consumption_payload(
            cpe, "2000-01-02 00:00:00", "2000-01-01 00:00:00"
        )
        try:
            async with asyncio.timeout(timeout):
                async with self._session.post(
                    API_URL, json=payload, headers=self._get_headers()
                ) as response:
                    status = response.status
                    recaptcha = bool(response.headers.get("recaptcha"))
        except TimeoutError:
            return
        except aiohttp.ClientError as ex:
            raise ERedesConnectionError(f"Failed to reach E-Redes: {ex}") from ex
        if status == 401:
            raise ERedesAuthenticationError("Token rejected by E-Redes")
        if status == 403:
            if recaptcha:
                raise ERedesConnectionError(
                    "E-Redes presented a bot challenge; try again later"
                )
            raise ERedesAuthenticationError("Token rejected by E-Redes")
        if status == 200:
            return
        if 400 <= status < 500:
            # E-Redes answered the request itself, so authentication had already
            # passed and only the parameters (the reversed range) were refused.
            _LOGGER.debug(
                "E-Redes accepted the token and rejected the probe: %s", status
            )
            return
        raise ERedesConnectionError(f"Unexpected status {status} from E-Redes")

    def token_claims(self) -> dict[str, Any] | None:
        """Decode the aat JWT payload without verifying its signature.

        Used for a cheap local check (expiry, and logging the issuer) before
        trusting a renewed token; E-Redes still verifies it on the first API
        call. Returns None when the value is not a JWT.
        """
        parts = self._aat_token.split(".")
        if len(parts) != 3:
            return None
        try:
            payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
            claims = json.loads(payload)
        # binascii.Error (bad base64) and json.JSONDecodeError are ValueErrors.
        except ValueError:
            return None
        return claims if isinstance(claims, dict) else None

    def update_access_token(self, access_token: str) -> None:
        """Update the access token."""
        self._apply_access_token(access_token)

    async def validate_token(self, cpe: str) -> bool:
        """Validate the token by making a simple API call.

        Args:
            cpe: The CPE to use for validation (must be a real CPE for the user)

        Returns:
            True if the token is valid, False otherwise
        """
        try:
            end_date = datetime.now()
            start_date = end_date.replace(hour=0, minute=0, second=0, microsecond=0)
            await self.get_consumption(cpe, start_date, end_date)
            return True
        except ERedesAuthenticationError:
            return False
        except ERedesConnectionError:
            raise
        except ERedesError:
            # Other errors mean the token is valid but something else failed
            return True

    def _get_headers(self) -> dict[str, str]:
        """Get headers for API requests."""
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
            ),
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/consumptions/history",
            "User-Agent-Context": "WEB",
            "Show-Loader": "true",
            "Cookie": self._cookie_header,
        }
        # Also include Authorization-Request header if we have the aat token
        if self._aat_token:
            headers["Authorization-Request"] = self._aat_token
        return headers

    async def get_consumption(
        self,
        cpe: str,
        start_date: datetime,
        end_date: datetime,
    ) -> ConsumptionData:
        """Fetch consumption data for the specified date range.

        Args:
            cpe: The CPE (meter) identifier
            start_date: Start of the date range
            end_date: End of the date range

        Returns:
            ConsumptionData with readings for the specified period

        Raises:
            ERedesAuthenticationError: If authentication fails
            ERedesConnectionError: If connection fails
            ERedesError: For other API errors
        """
        # Format dates for API
        start_str = start_date.strftime("%Y-%m-%d %H:%M:%S")
        end_str = end_date.strftime("%Y-%m-%d %H:%M:%S")

        payload = self._consumption_payload(cpe, start_str, end_str)

        try:
            async with self._session.post(
                API_URL,
                json=payload,
                headers=self._get_headers(),
            ) as response:
                # Capture refreshed session cookie from response
                self._refresh_session_from_response(response)

                if response.status == 401:
                    raise ERedesAuthenticationError(
                        "Token expired - please update your token"
                    )

                if response.status == 403:
                    if response.headers.get("recaptcha"):
                        raise ERedesConnectionError(
                            "E-Redes presented a bot challenge; try again later"
                        )
                    raise ERedesAuthenticationError("Access denied - invalid token")

                if response.status != 200:
                    raise ERedesError(
                        f"API request failed with status {response.status}"
                    )

                data = await response.json()
                return self._parse_consumption_response(cpe, data, start_date, end_date)

        except ERedesError:
            raise
        except Exception as ex:
            _LOGGER.exception("Error fetching consumption data")
            raise ERedesConnectionError(f"Failed to fetch data: {ex}") from ex

    def _refresh_session_from_response(self, response: Any) -> None:
        """Update session cookie from API response Set-Cookie header."""
        set_cookie = response.headers.get("Set-Cookie", "")
        if "PHPSESSID=" in set_cookie:
            # Extract new PHPSESSID
            match = re.search(r"PHPSESSID=([^;]+)", set_cookie)
            if match:
                new_phpsessid = match.group(1)
                old_phpsessid = self._cookies.get("PHPSESSID", "")
                if new_phpsessid != old_phpsessid:
                    self._cookies["PHPSESSID"] = new_phpsessid
                    self._cookie_header = self._build_cookie_header(self._cookies)
                    _LOGGER.debug("Session refreshed with new PHPSESSID")

    def _parse_consumption_response(
        self,
        cpe: str,
        data: dict[str, Any],
        start_date: datetime,
        end_date: datetime,
    ) -> ConsumptionData:
        """Parse the consumption API response.

        Response format:
        {
            "Body": {
                "Success": true,
                "Result": {
                    "utilitiesDevices": [{
                        "meterLoadCurves": [{
                            "register": "A+",
                            "loadCurves": [{
                                "loadCurveTimestamp": "2026-01-05T00:15:00Z",
                                "meterLoadCurve": 0.052,
                                "meterLoadCurveUnitMeasurement": "kwh"
                            }]
                        }]
                    }]
                }
            }
        }
        """
        readings: list[ConsumptionReading] = []

        try:
            body = data.get("Body", {})
            if not body.get("Success", False):
                _LOGGER.warning("API returned unsuccessful response")
                raise ERedesError("API returned unsuccessful response")

            result = body.get("Result", {})
            devices = result.get("utilitiesDevices", [])

            for device in devices:
                load_curves_groups = device.get("meterLoadCurves", [])
                for group in load_curves_groups:
                    # We want "A+" register (active energy import)
                    register = group.get("register", "")
                    if register != "A+":
                        continue

                    load_curves = group.get("loadCurves", [])
                    # Collect the group's series before converting: resolving
                    # the repeated autumn hour needs the readings in order,
                    # not one timestamp at a time.
                    local_timestamps: list[datetime] = []
                    values_wh: list[float] = []
                    for curve in load_curves:
                        timestamp_str = curve.get("loadCurveTimestamp")
                        value = curve.get("meterLoadCurve")
                        unit = curve.get("meterLoadCurveUnitMeasurement", "").lower()

                        if timestamp_str and value is not None:
                            # Naive Lisbon wall clock — the trailing Z is a lie
                            timestamp = self._parse_timestamp(timestamp_str)
                            if timestamp is None:
                                raise ERedesError(
                                    "Unparseable load curve timestamp: "
                                    f"{timestamp_str!r}"
                                )
                            # Value is in kWh, convert to Wh for internal use
                            values_wh.append(
                                float(value) * 1000 if unit == "kwh" else float(value)
                            )
                            local_timestamps.append(timestamp)

                    readings.extend(
                        ConsumptionReading(timestamp=timestamp, value_wh=value_wh)
                        for timestamp, value_wh in zip(
                            _to_utc_series(local_timestamps), values_wh, strict=True
                        )
                    )

        except ERedesError:
            raise
        except (AttributeError, KeyError, TypeError, ValueError) as ex:
            _LOGGER.exception("Error parsing consumption response: %s", ex)
            raise ERedesError(f"Error parsing consumption response: {ex}") from ex

        # Sort readings by timestamp
        readings.sort(key=lambda r: r.timestamp)

        return ConsumptionData(
            cpe=cpe,
            readings=readings,
            start_date=start_date,
            end_date=end_date,
        )

    def _parse_timestamp(self, timestamp_str: str) -> datetime | None:
        """Parse a load-curve timestamp into a naive Lisbon wall-clock time.

        The ``Z`` suffix is stripped by the format, not honoured: these are
        local times (see ``_to_utc_series``). The result stays naive; the
        caller converts the series to UTC once it has the readings in order.
        """
        formats = [
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(timestamp_str, fmt)
            except ValueError:
                continue
        return None
