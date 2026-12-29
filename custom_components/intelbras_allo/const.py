"""Constants for the Intelbras Allo integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "intelbras_allo"
MANUFACTURER: Final = "Intelbras"
DEFAULT_MODEL: Final = "Allo"
DEFAULT_NAME: Final = "Allo"

# Config entry keys.
CONF_API_HOST: Final = "api_host"
CONF_USER_ID: Final = "user_id"
CONF_USER_TOKEN: Final = "user_token"
CONF_SN: Final = "sn"

DEFAULT_API_HOST: Final = "apis-us-west.cloudedge360.com"

# App identification sent in the signed-token payload.
APP_VER: Final = "2.4.6"
APP_VER_CODE: Final = "89"
SOURCE_APP: Final = "38"

SCAN_INTERVAL: Final = timedelta(seconds=30)
REQUEST_TIMEOUT: Final = 20

# Cloud result codes. 1001 is "ok, with region hint"; it carries full data.
SUCCESS_CODES: Final = frozenset({"0", "1000", "1001"})
# Codes that mean the token is no longer accepted and the user must re-authenticate.
AUTH_ERROR_CODES: Final = frozenset({"1002", "1023"})

# Device shadow data-point (DP) codes used by this integration.
DP_RELAY_TRIGGER: Final = "824"  # write 1 to pulse the gate relay open
DP_RELAY_ENABLE: Final = "194"  # relay feature enabled (1 = enabled)
DP_WIFI_SIGNAL: Final = "1007"  # Wi-Fi signal, vendor scale (about 0-100)
DP_SD_STATUS: Final = "114"  # SD card status (1 = mounted/normal)
DP_SD_TOTAL: Final = "115"  # SD total capacity, e.g. "59.449G"
DP_SD_USED: Final = "116"  # SD used capacity, e.g. "0.505G"
DP_FIRMWARE: Final = "52"  # firmware version, e.g. "4.0.7"
DP_IP: Final = "126"  # device IP address
DP_MAC: Final = "56"  # device MAC address
DP_MODEL: Final = "100"  # base64-encoded device model string
