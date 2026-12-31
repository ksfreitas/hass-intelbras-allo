# Architecture

## Overview

- Home Assistant custom integration `intelbras_allo` for the Intelbras Allo Wi-Fi video doorbell, set up through the config flow.
- The vendor cloud (Meari / CloudEdge) provides sign-in, device properties, the newest message and live push notifications.
- Live video comes from the doorbell over PPCS/UDP, is re-served by a local RTSP server, and the Home Assistant camera reads that server.
- Entities: camera, doorbell event, sensors, binary sensors, gate and reboot buttons, and a night vision select.
- Each config entry is one doorbell, keyed by its serial number; the motion, person and night vision entities appear only when the device reports the capability.
- Decision records go in `docs/adr/`.

## Stack

- Python with `type` alias statements (PEP 695), so Python 3.12 or newer.
- Home Assistant 2025.8.0 or newer (`hacs.json`); `ffmpeg` is a manifest dependency for camera stills.
- `paho-mqtt>=2.0.0` is the only requirement in `manifest.json` (live push).
- `cryptography` and `aiohttp` are imported but not declared in the manifest; the HTTP session is Home Assistant's shared one.
- Strings in `strings.json` and `translations/` (en, pt-BR); parts of `p2p/` are adapted from an MIT-licensed community project (`p2p/LICENSE`).
- Tests are `unittest` modules in `tests/`; the repository has no test runner config, and `validate.yml` runs only hassfest and HACS checks.

## Modules

Paths are relative to `custom_components/intelbras_allo/`.

- `__init__.py`: setup and unload; creates the client and coordinator, starts video when supported, forwards the platforms and starts the push task.
- `api.py`: cloud client with sign-in helpers, token-signed calls, device list and record, newest message, push settings, shadow read and DP write.
- `binary_sensor.py`: connectivity and relay-enabled sensors, plus capability-gated motion and person sensors that stay on for 30 s.
- `button.py`: gate button (pulses the relay) and reboot button.
- `camera.py`: Home Assistant camera; its stream is the local RTSP URL and its still image comes from ffmpeg.
- `config_flow.py`: config flow (sign-in menu with password or session token, device pick, serial fallback, reconfigure, reauth) and options flow (quality, audio, RTSP exposure, port and credentials).
- `const.py`: config keys, cloud result codes, DP codes, timings and RTSP defaults.
- `coordinator.py`: `AlloCoordinator`, which polls the shadow and newest message every 30 s and turns new messages into events.
- `entity.py`: base entity with the unique id per device and key, and the device info.
- `event.py`: doorbell event entity that fires `ring`.
- `hub.py`: `AlloStreamHub`, one shared upstream per video quality, with subscribers, keyframe cache and idle stop.
- `push.py`: live MQTT subscription, ring detection with a 10 s debounce, retry and renewal.
- `rtsp.py`: RTSP 1.0 server with TCP-interleaved or UDP RTP, Digest auth, SDP and RTCP sender reports.
- `select.py`: night vision select (auto, day, night).
- `sensor.py`: last event time, Wi-Fi signal, SD total and used, firmware and IP address.
- `p2p/__init__.py`: re-exports `MediaFrame`, `PpcsError`, `PpcsStream` and `stream_ids`.
- `p2p/media.py`: `MediaFrame`, one H.264 access unit or G.711 audio chunk.
- `p2p/ppcs.py`: legacy PPCS transport with init string and UUID decoding, packet cipher, peer discovery and reliable channels over UDP.
- `p2p/protocol.py`: 60-byte VVP command packets (start live, stop, heartbeat) with MD5 auth.
- `p2p/quality.py`: picks the SD and HD VVP stream ids from the device capability.
- `p2p/stream.py`: `PpcsStream`, one live session with keyframe gate, heartbeat, and silence and idle rules.
- `tests/`: ten `unittest` modules for API, config flow, controls, messages, P2P, push, RTSP, hub, camera and video options.

## Main Flows

**Sign-in and token**

1. Setup, reconfigure and reauthentication start with a menu: e-mail and password, or an existing session (user ID, session token and server).
2. With a password, `async_login` looks up the account's regional API host, then logs in with the password 3DES-encrypted; the password is not stored.
3. With a token, the server must be under `cloudedge360.com` (or the one already saved) and the token is probed with the push settings call; no e-mail is stored.
4. The entry stores the API host, user id, user token and serial number, plus e-mail, country code and phone code after a password sign-in.
5. Every later call is signed with the user token (HMAC-SHA1), so the password is not sent again.
6. Device discovery lists the account's devices: one is added at once, several show a picker, and none makes the flow ask for the serial number.
7. Reconfigure and reauthentication keep the entry, its options and its serial number; the new session must be able to read that doorbell, and an account that lists other devices only is refused.
8. Cloud codes 1002 and 1023 mean the token was rejected: the coordinator raises `ConfigEntryAuthFailed` and Home Assistant starts reauthentication.

**Polling every 30 s (device properties and newest message)**

1. `AlloCoordinator` reads the device shadow first; a failure fails the update, so the connectivity sensor turns off.
2. It then reads the newest message, looking up the device record until it is found and keeping it after that; reading does not consume the message, and a failure there is only logged at debug level.
3. The first message seen is the baseline and raises no event; a later message with a newer time becomes an event of its kind (motion, visitor, noise, cry, person or other).
4. A visitor message is skipped when a live push ring arrived within the last 90 s.

**Live push for the doorbell ring**

1. `AlloPush.async_run`, started in setup, gets the push broker settings from the cloud and connects over MQTT with TLS (paho-mqtt), subscribing at QoS 2 to the account's update topic.
2. Every push message first asks the coordinator for a refresh.
3. A push whose result msgid is 111 or 134 is a ring; repeats within 10 s are ignored.
4. A ring makes the coordinator emit `visitor`, and the doorbell event entity fires `ring`.
5. A refused connection or failed settings request retries after 60 s; the subscription is renewed every 12 hours.

**Property writes (gate, reboot and night vision)**

1. The gate button writes DP 824 = 1, which pulses the relay; the reboot button writes DP 800 = "1".
2. The night vision select writes DP 113 (0 auto, 1 day, 2 night) and then requests a coordinator refresh; the buttons do not refresh.
3. All writes go through `async_set_dp`; a cloud refusal raises `HomeAssistantError`.

**Video path (PPCS/UDP, then RTSP, then camera)**

1. Setup starts video only when the device record says `deviceP2P` is `ppcs`; two `AlloStreamHub`s are created, for `hd` and `sd`.
2. A hub's upstream fetches the device record on each connect, takes the VVP stream id of its quality, and runs one `PpcsStream` on a daemon thread.
3. `PpcsStream` finds the doorbell over PPCS (rendezvous roots, UDP hole punching, peer confirmation), sends VVP START_LIVE on control channel 0 and reads media from channel 1.
4. One upstream per quality is shared by all clients: it runs only while there are subscribers and stops 30 s after the last one leaves.
5. A new subscriber gets the cached keyframe at once, then video from the next keyframe; a subscriber whose queue fills is drained and resumes at a keyframe.
6. The RTSP server serves `/hd` and `/sd`; each PLAY is one subscriber, and DESCRIBE waits up to 10 s for the SPS and PPS.
7. By default RTSP binds to 127.0.0.1 on an ephemeral port with no credentials; if the user exposes it with a username and password, it binds 0.0.0.0 on the chosen port (default 8654) with Digest auth, and it falls back to loopback when credentials are missing or the port is taken.
8. The camera entity is added only when the stream started at setup; its source is `rtsp://127.0.0.1:<port>/<quality>`, with credentials in the URL only when exposed, and its still image is grabbed by ffmpeg from the same URL by a 10 s timer, which backs off up to 60 s on failures.
9. Reconnects: the stream ends a session at once when the doorbell closes it (packet 0xF0) or after 8 s without any packet, re-sends START_LIVE after 5 s without video and fails after 15 s; the hub retries with a 2 s backoff doubling to 30 s, reset after a session that delivered frames.
10. RTSP clients stay connected through a reconnect and resume at the next keyframe, since each new session starts with a keyframe gate.
11. On unload the RTSP server stops first, then each hub closes.

## reconfigure-and-session-token — 2026-12-30

- The config flow has a reconfigure step, and setup, reconfigure and reauthentication share a menu with two credential steps (password or session token). See [ADR-001](docs/adr/001-reconfigure-and-session-token.md).
- Entry data keys for e-mail, country and phone code are optional: they exist only after a password sign-in.
- Cloud errors from the device state read and write carry no request or response text.

## CodeAdvisor Conventions

- language: en-US
- docs_location: root
- project_skills_dir: none
- adr_policy: full
- issue_tracker: GitHub Issues
- branch_template: <type>/<short-description>
- commit_types: feat, bug, hotfix, chore
- sonarqube_mode: none
