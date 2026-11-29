"""Constants for the E-REDES integration."""

from typing import Final

DOMAIN: Final = "eredes"

# Configuration keys
CONF_CPE: Final = "cpe"
CONF_ACCESS_TOKEN: Final = "access_token"

# Legacy config keys migrated to CONF_ACCESS_TOKEN (see async_migrate_entry)
LEGACY_TOKEN_KEYS: Final = ("session_cookie", "aat_token")

# API endpoints
BASE_URL: Final = "https://balcaodigital.e-redes.pt"
API_URL: Final = f"{BASE_URL}/ms/reading/data-usage/edm/get"

# Timing
DEFAULT_SCAN_INTERVAL: Final = 3600  # 1 hour in seconds

# API request types
REQUEST_TYPE_15MIN: Final = "3"  # 15-minute interval readings

# Sensor keys
SENSOR_ENERGY: Final = "energy"
SENSOR_POWER: Final = "power"

# Renewed tokens are checked locally (see config_flow._check_renewed_token): the
# aat value must be a JWT that does not expire within the margin below. E-Redes'
# data endpoint is too slow (60+ s) to validate with, so ERedesClient.check_token
# asks E-Redes about the token separately.
TOKEN_EXPIRY_MARGIN_SECONDS: Final = 60

# Issuer seen on a live aat (docs/adr/0001-manual-token-paste-auth.md). Logged at
# debug when a renewed token carries a different one, but deliberately not
# enforced: the aat is minted by Microsoft Entra, whose tokens usually carry a
# login.microsoftonline.com issuer URL, and no offline check can tell which value
# E-Redes actually issues. Rejecting on that guess could refuse every valid
# token; check_token() is what proves the token instead.
TOKEN_ISSUER: Final = "msauth-jwt"
