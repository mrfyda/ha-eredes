"""Data models for the E-REDES API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

# Load-curve timestamps are Lisbon wall-clock time despite their ``Z`` suffix
# (see CONTEXT.md → Load curve and docs/adr/0004).
LISBON = ZoneInfo("Europe/Lisbon")


def _lisbon_date(value: date) -> date:
    """Return the Europe/Lisbon calendar date for a ``date`` or ``datetime``.

    Aware datetimes are converted to ``Europe/Lisbon`` before extracting the
    date so summer (WEST, UTC+1) readings between 00:00 and 00:59 local time
    stay on their Lisbon calendar day instead of falling onto the previous UTC
    day. Naive datetimes and bare ``date`` objects are taken as-is.
    """
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(LISBON).date()
        return value.date()
    return value


@dataclass
class ConsumptionReading:
    """A single consumption reading from E-REDES."""

    timestamp: datetime
    value_wh: float  # Energy in Wh for this interval

    @property
    def value_kwh(self) -> float:
        """Get value in kWh."""
        return self.value_wh / 1000


@dataclass
class ConsumptionData:
    """Consumption data from E-REDES."""

    cpe: str
    readings: list[ConsumptionReading]
    start_date: datetime
    end_date: datetime

    @property
    def total_kwh(self) -> float:
        """Get total consumption in kWh."""
        return sum(r.value_kwh for r in self.readings)

    def get_readings_for_date(self, target: date) -> list[ConsumptionReading]:
        """Get readings whose Europe/Lisbon calendar date matches ``target``."""
        target_date = _lisbon_date(target)
        return [r for r in self.readings if _lisbon_date(r.timestamp) == target_date]
