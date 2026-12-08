"""E-REDES API client library."""

from .client import ERedesClient
from .exceptions import (
    ERedesAuthenticationError,
    ERedesConnectionError,
    ERedesError,
)
from .models import LISBON, ConsumptionData, ConsumptionReading

__all__ = [
    "LISBON",
    "ConsumptionData",
    "ConsumptionReading",
    "ERedesAuthenticationError",
    "ERedesClient",
    "ERedesConnectionError",
    "ERedesError",
]
