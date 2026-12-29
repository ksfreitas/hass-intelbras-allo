# Intelbras Allo for Home Assistant

A custom integration for the **Intelbras Allo** Wi-Fi video doorbell. It talks to
the Allo cloud (Meari / CloudEdge) to open the gate relay and to read device
status. It is an unofficial, community project.

> **Disclaimer.** This project is not affiliated with, endorsed by, or sponsored
> by Intelbras or Meari. Use it at your own risk. It is not a security product
> and does not replace the doorbell's own functions or any safety procedure.

## Status

This first release covers what works reliably today over the cloud:

- **Open gate** — pulses the doorbell's relay (the "social" gate output).
- **Sensors** — Wi-Fi signal, SD card capacity and usage, firmware, IP address.
- **Diagnostics** — connectivity and whether the relay feature is enabled.

Planned for later releases (they need a different channel than the one used here):

- **Live video / RTSP** for the DVR and a Home Assistant camera.
- **Doorbell press (ring) events** in real time.
- **E-mail/password login** so setup does not need a token.

## Supported device

Intelbras Allo video doorbells on the Allo app (Meari / CloudEdge / `ppstrong`
platform). It was developed against an Allo doorbell reporting firmware `4.0.7`.

## How it authenticates

The integration uses your account's long-lived cloud token directly, so there is
no password stored or sent on each request. You provide four values once:

| Field | What it is |
| --- | --- |
| User ID | Numeric id of your Allo account. |
| User token | The account token (a long `uuid-...` string). |
| Device serial number (SN) | The doorbell SN, e.g. `ppscXXXXXXXXXXXX`. |
| Cloud server host | Your region's API host (default `apis-us-west.cloudedge360.com`). |

These can be read once from the app's network traffic (for example with a TLS
proxy such as mitmproxy, or from a known-good request). A friendlier
e-mail/password login is on the roadmap.

## Installation

### HACS (custom repository)

1. In HACS, open the menu, then **Custom repositories**.
2. Add `https://github.com/ksfreitas/hass-intelbras-allo` with category **Integration**.
3. Install **Intelbras Allo** and restart Home Assistant.
4. Go to **Settings > Devices & services > Add integration** and search for **Intelbras Allo**.

### Manual

1. Copy `custom_components/intelbras_allo` into the `custom_components` folder of
   your Home Assistant configuration.
2. Restart Home Assistant.
3. Add the integration as described above.

## Entities

| Entity | Type | Notes |
| --- | --- | --- |
| Open gate | Button | Pulses the relay to open the gate. The relay is momentary; there is no open/closed feedback. |
| Wi-Fi signal | Sensor (%) | Signal strength reported by the device. |
| SD card capacity | Sensor (GB), diagnostic | Total SD size. |
| SD card used | Sensor (GB), diagnostic | Used SD space. |
| Firmware | Sensor, diagnostic | Firmware version. |
| IP address | Sensor, diagnostic | Local IP of the doorbell. |
| Connectivity | Binary sensor (connectivity), diagnostic | On while the cloud poll succeeds. Always available. |
| Relay enabled | Binary sensor, diagnostic | Whether the relay feature is enabled on the device. |

The device state is polled every 30 seconds.

## Automations

[`automations-example.yaml`](automations-example.yaml) has two examples: a
device-offline notification and an SD-card-almost-full warning. Replace the
service name and entity ids with your own.

## Limitations

- Cloud only: Home Assistant and the Allo cloud must both be reachable. If the
  cloud or the internet is down, the gate button and the sensors do not work.
- The gate button is momentary and reports no open/closed state. Pair it with a
  real gate sensor if you need the position.
- Live video and real-time ring events are not in this release (see Status).

## Support

If this integration is useful to you, you can support its development through
[GitHub Sponsors](https://github.com/sponsors/ksfreitas).

## License

MIT. See [LICENSE](LICENSE).
