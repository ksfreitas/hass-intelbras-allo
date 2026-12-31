# Intelbras Allo for Home Assistant

<p align="center"><img src="assets/icon.svg" width="128" alt="Intelbras Allo icon"></p>

A custom integration for the **Intelbras Allo** Wi-Fi video doorbell. It talks to
the Allo cloud (Meari / CloudEdge) to open the gate relay and to read device
status. The live video comes from the doorbell over your local network. It is an
unofficial, community project.

> **Disclaimer.** This project is not affiliated with, endorsed by, or sponsored
> by Intelbras or Meari. Use it at your own risk. It is not a security product
> and does not replace the doorbell's own functions or any safety procedure.

## Status

The integration covers what works reliably today. Everything runs over the cloud
except the camera, which needs the doorbell on your network:

- **Open gate** — pulses the doorbell's relay (the "social" gate output).
- **Reboot doorbell** — restarts the doorbell. It is offline until it comes back.
- **Sensors** — Wi-Fi signal, SD card capacity and usage, firmware, IP address.
- **Diagnostics** — connectivity and whether the relay feature is enabled.
- **Doorbell ring event** — fires a `ring` event when the doorbell is pressed,
  received through the cloud's live notifications (MQTT); the 30-second poll is
  a fallback. Confirmed with a real press.
- **Motion** — binary sensor, on for 30 seconds after a motion or person
  message. Created only if the doorbell reports motion detection.
- **Person** — binary sensor, on for 30 seconds after a person message. Created
  only if the doorbell reports person detection.
- **Last event** — timestamp sensor with the message `type` and `code` as
  attributes.
- **Night vision** — select for the camera's day/night mode: Automatic, Day or
  Night. Only on doorbells that declare the day/night mode.
- **Camera** — the doorbell's live video through a local RTSP server. It shows
  SD (360p) by default, or HD (1080p) if you choose it. It needs the doorbell
  on your network. See [Camera and RTSP](#camera-and-rtsp).

## Supported device

Intelbras Allo video doorbells on the Allo app (Meari / CloudEdge / `ppstrong`
platform). It was developed against an Allo doorbell reporting firmware `4.0.7`.

## Sign in

Add the integration, choose **E-mail and password** and sign in with your Allo
app account. Home Assistant finds the region, signs in the same way the app does
and lists your devices. If none is listed, it asks for the serial number (SN).

The password is not stored: only the account token is kept, and each request is
signed with it. If the cloud stops accepting the token, Home Assistant asks you
to sign in again.

The cloud may allow only one session per account. To keep your phone signed in,
create a second Allo account, share the doorbell with it and use that account
here.

> **Important.** The cloud accepts only one session per account. Use an account
> dedicated to Home Assistant (preferably one the doorbell is shared with) and do
> not log it in on any phone or other app. Logging in to that account anywhere
> else breaks the integration until you sign in again in Home Assistant.

### Change the account

To change the password, or to use another account that can see the same
doorbell, open the integration entry and choose **Reconfigure** from its menu.
The entities and options are kept, and there is no need to remove the
integration.

### Session token (advanced)

Instead of e-mail and password you can enter an existing session: the user ID,
the session token and the server (`apis-us-west.cloudedge360.com` by default).
All three must belong to the same session. The server must be a
`cloudedge360.com` address; when you change an existing entry, the server
already saved is also accepted. This option is offered when you add the
integration, on **Reconfigure** and when Home Assistant asks you to sign in
again. The token gives full access to the account: do not share it.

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
| Reboot doorbell | Button | Restarts the doorbell. It is offline until it comes back. |
| Doorbell | Event (doorbell), event type `ring` | Fires `ring` when the doorbell is pressed. It comes from the cloud's live notifications (MQTT); the 30-second poll is a fallback. |
| Wi-Fi signal | Sensor (%) | Signal strength reported by the device. |
| SD card capacity | Sensor (GB), diagnostic | Total SD size. |
| SD card used | Sensor (GB), diagnostic | Used SD space. |
| Firmware | Sensor, diagnostic | Firmware version. |
| IP address | Sensor, diagnostic | Local IP of the doorbell. |
| Last event | Sensor (timestamp), attributes `type` and `code` | Timestamp of the newest message from the cloud. |
| Connectivity | Binary sensor (connectivity), diagnostic | On while the cloud poll succeeds. Always available. |
| Relay enabled | Binary sensor, diagnostic | Whether the relay feature is enabled on the device. |
| Motion | Binary sensor (motion) | Only on doorbells that report motion detection. On for 30 seconds after a motion or person message. Motion detection must be turned on in the doorbell for these messages to exist. |
| Person | Binary sensor | Only on doorbells that report person detection. On for 30 seconds after a person message. |
| Camera | Camera | The doorbell's live video, served by the local RTSP server. Shows SD (360p) by default, or HD (1080p) if you choose it under Camera quality. Created only on doorbells that support the PPCS video channel. See [Camera and RTSP](#camera-and-rtsp). |
| Night vision | Select (Automatic, Day, Night) | Sets the camera's day/night mode. Only on doorbells that declare the day/night mode. |

The device state is polled every 30 seconds.

The motion, person and last event sensors read the cloud's message list. The
integration reads the newest message every 30 seconds, and a live notification
brings that read forward. Reading the messages consumes nothing on the server.

## Camera and RTSP

The camera shows the doorbell's live video. It connects to the doorbell on your
local network, so the doorbell must be on the same network as Home Assistant.
The cloud is still needed to find the doorbell.

The camera works without any setting. Then the RTSP server listens on this
machine only, for Home Assistant alone.

The thumbnail of the camera is refreshed every 10 seconds, also with no screen
open. This keeps the video session with the doorbell open all the time, with
its network traffic, for as long as the camera entity is enabled; disable the
entity if you do not want that.

The camera shows SD (360p) by default. To show HD (1080p) instead, go to
**Settings > Devices & services > Intelbras Allo**, then **Configure**, and set
**Camera quality** under **Live video** to **HD (1080p)**. This option only
changes the Home Assistant camera. It does not affect the `/hd` and `/sd`
streams, which the RTSP server serves to other apps either way.

The camera has the doorbell's sound by default. Turn off **Camera audio** under **Live video** to remove it from the Home Assistant camera and from the RTSP streams; the video is not affected.

To let a DVR or another app open the video, enable the option:

1. Go to **Settings > Devices & services > Intelbras Allo**, then **Configure**.
2. Under **Live video**, turn on **Serve on the network**.
3. Set the port (8654 by default), a username and a password. A random password
   is suggested. The port must be free on this machine.
4. Save. The integration reloads and serves the video on the network.

Then open the stream at the address of the Home Assistant machine (`HA_IP`):

- `rtsp://USER:PASSWORD@HA_IP:8654/hd` for 1080p
- `rtsp://USER:PASSWORD@HA_IP:8654/sd` for 360p

The audio is G.711. The password is sent with RTSP digest authentication, so it
does not cross the network in clear text. The video itself is not encrypted, so
keep the port on your local network: do not forward it on the router and do not
share the address outside your home.

If the port is already taken, the integration logs an error and keeps the video
on this machine only.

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

- Cloud only, except the camera: Home Assistant and the Allo cloud must both be
  reachable. If the cloud or the internet is down, the gate button, the sensors
  and the ring event do not work.
- The gate button is momentary and reports no open/closed state. Pair it with a
  real gate sensor if you need the position.
- The live video needs the doorbell on the same network as Home Assistant. The
  cloud alone is not enough for it (see Camera and RTSP).
- The tested doorbell reports motion detection (by video, it has no infrared
  sensor) and no person detection, so it gets the motion sensor only.

## Support

If this integration is useful to you, you can support its development through
[GitHub Sponsors](https://github.com/sponsors/ksfreitas).

## Third-party code

The video transport in `custom_components/intelbras_allo/p2p/` is based on
Ha-CloudEdge-Meari by Anthony Jeanney, released under the MIT License.

## License

MIT. See [LICENSE](LICENSE).
