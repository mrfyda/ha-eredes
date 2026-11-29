"""Constants for the E-REDES integration."""

from typing import Final

DOMAIN: Final = "eredes"

# Configuration keys
CONF_CPE: Final = "cpe"
CONF_ACCESS_TOKEN: Final = "access_token"
CONF_WEBHOOK_ID: Final = "webhook_id"
CONF_PRICE_ENTITY: Final = "price_entity"
CONF_PRICE_SOURCE: Final = "price_source"
CONF_TARIFF_CYCLE: Final = "tariff_cycle"
CONF_VAT_PERCENT: Final = "vat_percent"  # legacy (1.3.0), see CONF_VAT_MODE
CONF_VAT_MODE: Final = "vat_mode"
CONF_LARGE_FAMILY: Final = "large_family"
CONF_LIVE_ENERGY_ENTITY: Final = "live_energy_entity"
CONF_BACKFILL_ENERGY_ENTITY: Final = "backfill_energy_entity"
CONF_BACKFILL_COST_ENTITY: Final = "backfill_cost_entity"
SENSOR_COOPERNICO_PRICE: Final = "coopernico_price"

VAT_NONE: Final = "none"
VAT_FULL: Final = "full"
VAT_AUTO: Final = "auto"

PRICE_SOURCE_NONE: Final = "none"
PRICE_SOURCE_COOPERNICO: Final = "coopernico_tf"
PRICE_SOURCE_SENSOR: Final = "sensor"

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
SENSOR_TOKEN_EXPIRY: Final = "token_expiry"

# Renewed tokens are checked locally (see config_flow._check_renewed_token): the
# aat value must be a JWT that does not expire within the margin below. E-Redes'
# data endpoint is too slow (60+ s) to validate with, so ERedesClient.check_token
# asks E-Redes about the token separately.
TOKEN_EXPIRY_MARGIN_SECONDS: Final = 60

# The aat is minted by E-Redes' own auth service, not Microsoft Entra: a freshly
# pasted token decodes with `iss: msauth-jwt` and `roles: [RESIDENTIAL]`
# (docs/adr/0001-manual-token-paste-auth.md). A renewed token carries the same
# claim, so a mismatch means the pasted value is not an aat at all and can be
# rejected without asking E-Redes.
TOKEN_ISSUER: Final = "msauth-jwt"
