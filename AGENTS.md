# AGENTS.md

Canonical guide for AI coding agents working on this repository.

## 1. Purpose

`intelbras_allo` is a Home Assistant custom integration for the Intelbras Allo Wi-Fi video doorbell.
It provides the gate, doorbell ring, sensors, night vision and reboot through the vendor cloud.
Live video and audio come over the camera's P2P protocol and can optionally be re-served as RTSP.

## 2. Stack

- Python, with Home Assistant 2025.8.0 or newer (see `hacs.json`).
- Requirements and dependencies are in `custom_components/intelbras_allo/manifest.json`: `paho-mqtt`, and `ffmpeg` for still pictures.
- Distributed through HACS as a custom repository.

## 3. Key directories

- `custom_components/intelbras_allo/`: the integration (entities, config flow, cloud API, stream hub, RTSP server).
- `custom_components/intelbras_allo/p2p/`: the P2P video and audio protocol, third-party MIT code.
- `tests/`: unittest suite.
- `.github/workflows/`: CI.
- Module details and main flows are in [ARCHITECTURE.md](ARCHITECTURE.md); decision records go in `docs/adr/`.

## 4. Tests and checks

- Run the tests from the repository root: `python -m unittest discover -s tests -t .`
- Use an environment with Home Assistant installed; the tests import the integration.
- Test files are `tests/test_<area>.py`; async tests use `unittest.IsolatedAsyncioTestCase`.
- No separate test requirements file is committed.
- CI (`.github/workflows/validate.yml`) runs only hassfest and HACS validation, not the tests.
- No lint or format configuration is committed.

## 5. Safety rules (apply to every task)

- Never trigger the gate relay (DP 824) on a real device, in tests or while developing. Tests use fakes.
- The vendor cloud allows one session per account: never sign in with the integration's account from another app or script while it is in use.
- Never log or commit secrets: the user token, the PPCS host key and init string (kept in `AlloDevice.record`), RTSP passwords or URLs that carry them, and device records.
- Where an exception message could carry a secret, log only its class name.
- Never serve video on the network without credentials.

## 6. Conventions and gotchas

- Create entities only when the doorbell reports the capability; do not publish features the device does not support.
- Do not add DP codes or message kinds by guessing: confirm them first.
- `hub.py`, `rtsp.py` and everything in `p2p/` must not import from Home Assistant. Search those paths for `homeassistant` to verify: expect no matches.
- Keep `strings.json`, `translations/en.json` and `translations/pt-BR.json` in sync.
- Keep the attribution headers and `p2p/LICENSE`: that code is third-party MIT code.
- The RTSP server stays on this machine unless the user exposes it.
- The video path is performance sensitive. The camera closes the session when the reader falls behind, so packet handling in `p2p/ppcs.py` must stay fast enough for the HD stream.
- DP writes differ in type: the gate takes the integer `1`, reboot takes the string `"1"` (see `const.py`).

## 7. Releases and commits

- Commits are `type(scope): Subject` in English, with types `feat`, `bug`, `hotfix` or `chore`; the scope is optional.
- A user-visible change bumps `version` in `manifest.json` and is released with a `vX.Y.Z` tag.
- Record user-visible changes in [CHANGELOG.md](CHANGELOG.md).
