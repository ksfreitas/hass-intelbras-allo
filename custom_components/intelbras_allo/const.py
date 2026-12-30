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
APP_VER: Final = "5.1.5"
APP_VER_CODE: Final = "515"
SOURCE_APP: Final = "38"
PARTNER_ID: Final = "38"

# Login. These are the public keys shipped inside the mobile app, not user secrets.
REDIRECT_HOST: Final = "apis.cloudedge360.com"
CA_KEY: Final = "bc29be30292a4309877807e101afbd51"
CA_SECRET: Final = "35a69fd1-6527-4566-b190-921f9a651488"
PASSWORD_KEY: Final = b"123456781234567812345678"  # 3DES-CBC
PASSWORD_IV: Final = b"01234567"
LOGIN_OK_CODE: Final = "1001"

CONF_EMAIL_ADDRESS: Final = "email"
CONF_COUNTRY_CODE: Final = "country_code"
CONF_PHONE_CODE: Final = "phone_code"
DEFAULT_COUNTRY_CODE: Final = "BR"
DEFAULT_PHONE_CODE: Final = "55"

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
DP_NIGHT_VISION: Final = "113"  # night vision mode: 0 auto, 1 day, 2 night
DP_REBOOT: Final = "800"  # write the string "1" to reboot the doorbell

# msgid values the cloud pushes when somebody presses the doorbell button.
RING_MSGIDS: Final = frozenset({111, 134})
# Several pushes may arrive for one press.
RING_DEBOUNCE_SECONDS: Final = 10
PUSH_REFRESH_INTERVAL: Final = timedelta(hours=12)
PUSH_RETRY_SECONDS: Final = 60

# Kind of each cloud message type (field imageAlertType). 1 PIR, 2 motion,
# 3 visitor, 6 noise, 7 baby cry, 11 human body, 20 person.
MESSAGE_KINDS: Final = {
    1: "motion",
    2: "motion",
    3: "visitor",
    6: "noise",
    7: "cry",
    11: "person",
    20: "person",
}
MOTION_HOLD_SECONDS: Final = 30
# A ring seen by the live push also shows up in the next polls; ignore it there.
RING_CROSS_SOURCE_SECONDS: Final = 90

# Live video. The RTSP server stays on this machine unless the user exposes it.
CONF_RTSP_EXPOSE: Final = "expose_rtsp"
CONF_RTSP_PORT: Final = "rtsp_port"
CONF_RTSP_USERNAME: Final = "rtsp_username"
CONF_RTSP_PASSWORD: Final = "rtsp_password"
DEFAULT_RTSP_EXPOSE: Final = False
DEFAULT_RTSP_PORT: Final = 8654
DEFAULT_RTSP_USERNAME: Final = "allo"
RTSP_PORT_MIN: Final = 1024
RTSP_PORT_MAX: Final = 65535
RTSP_LOCAL_HOST: Final = "127.0.0.1"
RTSP_EXPOSED_HOST: Final = "0.0.0.0"
RTSP_URL_HINT: Final = "rtsp://USER:PASSWORD@HOME_ASSISTANT_IP:PORT/hd"
# Streams served over RTSP: /hd (1080p) and /sd (360p).
VIDEO_QUALITIES: Final = ("hd", "sd")
# Stream that the Home Assistant camera entity shows, one of VIDEO_QUALITIES.
CONF_CAMERA_QUALITY: Final = "camera_quality"
DEFAULT_CAMERA_QUALITY: Final = "sd"
# Whether the video streams carry the doorbell's audio.
CONF_CAMERA_AUDIO: Final = "camera_audio"
DEFAULT_CAMERA_AUDIO: Final = True
