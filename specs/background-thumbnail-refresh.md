# Chore: Refresh the camera thumbnail in the background

## Chore Description

The still picture of the camera only gets newer while a dashboard that shows it is open. It must stay current in the background, refreshed every 10 seconds, so that the picture is already recent when a screen is opened.

Why it happens today: `AlloCamera.async_camera_image` is the only place that starts a new grab (besides the first one, when the entity is added). Home Assistant never asks for stills on its own: the picture card asks every 10 seconds, and only while it is visible. So with no screen open nothing is grabbed, and the next screen gets an old cached picture first. There is also a second effect: a grab is started only when the cached picture is strictly older than 10 seconds, so with a card asking every 10 seconds the picture tends to refresh every other request.

Behavior after the change:

| Situation | Result |
|---|---|
| No screen open | The integration grabs a still every 10 s |
| A screen is opened | It gets a picture at most a few seconds older than 10 s |
| The doorbell does not answer | Attempts back off to 20 s, 40 s and then 60 s; the last good picture is kept |
| It answers again | Back to every 10 s |
| Camera entity disabled or entry unloaded | The timer and the running grab are cancelled |

## Relevant Files

- `custom_components/intelbras_allo/camera.py`: owns the cached still, the single shared grab (`_start_refresh`) and the ffmpeg call. The timer and the backoff go here.
- `custom_components/intelbras_allo/hub.py`: `idle_seconds` is 10.0, the same as the new interval. The upstream session would stop just as the next grab arrives, and reconnecting to the doorbell takes seconds. It must be longer than the interval.
- `tests/test_camera.py`: existing tests of the cache, with a fake hass and coordinator; add the new cases.
- `tests/test_hub.py`: check that no test depends on the default idle time.
- `README.md` (section "Camera and RTSP"), `ARCHITECTURE.md` (video path, the idle time and the still picture), `CHANGELOG.md`, `custom_components/intelbras_allo/manifest.json`.

## Step by Step Tasks

### [x] 1. Keep the upstream session between two grabs

- In `hub.py`, raise the default of `idle_seconds` from 10.0 to 30.0, with a comment saying that it must be longer than the interval of the camera thumbnail.

### [x] 2. Grab a still every 10 seconds

In `camera.py`:

- Replace `THUMBNAIL_MAX_AGE_SECONDS` usage with one constant for the interval, `THUMBNAIL_INTERVAL_SECONDS = 10`, used both by the timer and by the age check of `async_camera_image`.
- In `async_added_to_hass`, keep the first grab and register `async_track_time_interval(self.hass, self._async_tick, timedelta(seconds=THUMBNAIL_INTERVAL_SECONDS))` with `self.async_on_remove`.
- `_async_tick` calls `_start_refresh()`, which already shares a running grab, so ticks never pile up.
- Keep `async_camera_image` as it is apart from the constant: it serves the cache and still starts a grab when the picture is old, which covers the time while the timer is backing off.

### [x] 3. Back off while the doorbell does not answer

- Keep a count of consecutive failed grabs and the time before which `_async_tick` does nothing.
- After a failure (exception or empty image) the delay is `min(10 * 2 ** failures, 60)` seconds: 20, 40, then 60.
- A successful grab resets both.
- This limits the ffmpeg processes and the timeout warnings in the log while the doorbell is offline.

### [x] 4. Tests

In `tests/test_camera.py`:

- Adding the entity registers a 10 s timer, and removing it cancels the timer and the running grab.
- A tick grabs a new picture without any request for it.
- A tick while a grab is running does not start another.
- After failed grabs, ticks inside the delay do nothing, the delay grows and stops at 60 s, and a success resets it.
- A failed grab keeps the last good picture.

In `tests/test_hub.py` (or `test_camera.py`):

- The default idle time of the hub is longer than the thumbnail interval.

### [x] 5. Documentation and version

- `README.md`: the thumbnail is refreshed every 10 seconds, also with no screen open, which keeps the video session with the doorbell open all the time while the camera entity is enabled.
- `ARCHITECTURE.md`: the upstream stops 30 s after the last subscriber; the still picture is grabbed by a timer.
- `CHANGELOG.md`: `0.12.0` under "Changed", with the same two facts.
- `manifest.json`: `"version": "0.12.0"`.

### [x] 6. Validate

- Run the Validation Commands.

## Execution Notes

- Implemented on 2026-12-30. The backoff counts skipped timer ticks (1, 3, then 5) instead of comparing times, which gives the planned 20, 40 and 60 s.
- Validation: 155 tests pass, `hub.py` imports nothing from Home Assistant, and the IDE inspections show nothing to fix in the changed Python files.
- Not done: the `Validate` workflow (needs a push), the manual check on a real Home Assistant and the measurement of the cost of each grab.

## Validation Commands

- `python -m unittest discover -s tests -t .` (in an environment with Home Assistant installed): all existing and new tests pass.
- `git grep -n homeassistant -- custom_components/intelbras_allo/hub.py`: no matches.
- The `Validate` workflow (hassfest and HACS) passes after the push.
- Manual, on a real Home Assistant: close every screen that shows the camera, change something in front of it, wait 30 s and open the dashboard: the first picture already shows the change. The log has one upstream session, not one every 10 s.

## Notes

- **The doorbell now sends video all the time.** A 10 s refresh needs the session with the doorbell to stay open, with its network traffic and the CPU used to decrypt it, even when nobody is watching. Anything that already keeps a stream open (preload, a recorder, a detector) pays this cost today.
- The still uses the camera quality of the options. With HD, the permanent session is the HD one; the SD option is much lighter.
- No option to turn the background refresh off is included. Disabling the camera entity stops it.
- Home Assistant itself does not refresh stills in the background, and neither does a plain camera entity: cameras that look current take the snapshot on demand and fast. This chore goes further, as requested.
- Each refresh is one ffmpeg run that reads one frame. Its cost on a small machine should be measured after deploying.
