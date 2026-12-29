# Intelbras Allo for Home Assistant

<p align="center"><img src="assets/icon.svg" width="128" alt="Intelbras Allo icon"></p>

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
- **Doorbell ring event** — fires a `ring` event when the doorbell is pressed,
  received through the cloud's live notifications (MQTT). Not yet confirmed with
  a real press.

Planned for later releases (they need a different channel than the one used here):

- **Live video / RTSP** for the DVR and a Home Assistant camera.

## Supported device

Intelbras Allo video doorbells on the Allo app (Meari / CloudEdge / `ppstrong`
platform). It was developed against an Allo doorbell reporting firmware `4.0.7`.

## Sign in

Add the integration and sign in with the e-mail and password of your Allo app
account. Home Assistant finds the region, signs in the same way the app does and
lists your devices. If none is listed, it asks for the serial number (SN).

The password is not stored: only the account token is kept, and each request is
signed with it. If the cloud stops accepting the token, Home Assistant asks for
the password again.

The cloud may allow only one session per account. To keep your phone signed in,
create a second Allo account, share the doorbell with it and use that account
here.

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
| Doorbell | Event (doorbell), event type `ring` | Fires `ring` when the doorbell is pressed. It comes from the cloud's live notifications (MQTT), not from the 30-second poll, and has not yet been confirmed with a real press. |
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

The doorbell example below is not in that file. It runs when the doorbell event
entity records a ring. The `not_from` and `not_to` lines ignore changes to or
from `unavailable`, so a restart or a cloud outage does not trigger it.

```yaml
- alias: "Allo doorbell rang"
  trigger:
    - platform: state
      entity_id: event.allo_campainha
      not_from: unavailable
      not_to: unavailable
  action:
    - service: notify.my_pushover_target
      data:
        title: "Intelbras Allo"
        message: "Someone is at the door."
```

## Limitations

- Cloud only: Home Assistant and the Allo cloud must both be reachable. If the
  cloud or the internet is down, the gate button, the sensors and the ring event
  do not work.
- The gate button is momentary and reports no open/closed state. Pair it with a
  real gate sensor if you need the position.
- Live video is not in this release (see Status).

## Support

If this integration is useful to you, you can support its development through
[GitHub Sponsors](https://github.com/sponsors/ksfreitas).

## License

MIT. See [LICENSE](LICENSE).
