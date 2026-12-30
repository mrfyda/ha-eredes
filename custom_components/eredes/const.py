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

# Ask for a fresh token only when the stored data is older than this and the
# token is expired or rejected; the token itself dies after 91 minutes.
STALE_DATA_DAYS: Final = 7

# The aat is minted by E-Redes' own auth service, not Microsoft Entra: a freshly
# pasted token decodes with `iss: msauth-jwt` and `roles: [RESIDENTIAL]`
# (docs/adr/0001-manual-token-paste-auth.md). A renewed token carries the same
# claim, so a mismatch means the pasted value is not an aat at all and can be
# rejected without asking E-Redes.
TOKEN_ISSUER: Final = "msauth-jwt"
