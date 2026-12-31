# Changelog

All notable changes to this project are documented in this file.

## Unreleased

## 0.12.1 - 2026-12-31
### Fixed
- A video session that receives video but no keyframe is now restarted after 30 seconds. Such a session showed no picture and reported no error, so the camera and its thumbnail stayed frozen.

## 0.12.0 - 2026-12-30
### Changed
- The camera thumbnail is refreshed every 10 seconds, also with no screen open. Before, it was only refreshed while something asked for it, so a screen could start with an old picture.
- The video session with the doorbell stays open while the camera entity is enabled, and stops 30 seconds after its last user.

## 0.11.0 - 2026-12-30
### Added
- Reconfigure: change the password or the account of an entry without removing the integration.
- Session token option (user ID, session token and server) as an alternative to e-mail and password.
### Changed
- Setup and reauthentication start by asking how to sign in.
- Reauthentication checks that the account can see the configured doorbell.
### Fixed
- Errors from reading or changing the device state no longer include request or response details.

## 0.10.0 - 2026-12-30
### Added
- Night vision select (Automatic, Day or Night) for doorbells that declare the day/night mode.
- Reboot doorbell button, which restarts the doorbell.
### Fixed
- The daytime HD stream no longer drops every few seconds: packets are decrypted in one piece, about 20 times faster, which matters on low-power hardware.

## 0.9.1 - 2026-12-30
### Fixed
- The video reconnects at once when the doorbell ends the session, and after 8 seconds without any packet, instead of freezing for about 40 seconds.
### Changed
- The log records why a video stream stopped.

## 0.9.0 - 2026-12-29
### Added
- Camera audio option, on by default. Turn it off under Live video to get video-only streams from the Home Assistant camera and from the RTSP server.

## 0.8.3 - 2026-12-29
### Fixed
- Still pictures for thumbnails no longer take over 20 seconds on doorbells that send a keyframe only every few seconds.

## 0.8.2 - 2026-12-29
### Fixed
- Thumbnails load at once: the last picture is kept and refreshed in the background when it is older than 10 seconds, and simultaneous requests share one capture.

## 0.8.1 - 2026-12-29
### Fixed
- Clients that join the SD stream between its keyframes (one every 5 seconds) get a picture at once instead of failing.
- Audio starts together with the video.

## 0.8.0 - 2026-12-29
### Added
- Camera quality option under Live video in the Configure dialog: SD (360p) or HD (1080p) for the Home Assistant camera.
### Changed
- The Home Assistant camera shows SD (360p) by default. Before, it showed HD (1080p).

## 0.7.0 - 2026-12-29
### Added
- Camera entity with the doorbell's live video, served by a small RTSP server inside the integration. The doorbell must be on the same local network as Home Assistant.
- Serve on the network option under Live video: serves the /hd (1080p) and /sd (360p) RTSP streams to a DVR or other apps, protected by a username and password with RTSP digest authentication.
### Changed
- The minimum Home Assistant version is now 2025.8.0 (was 2025.1.0).
- The integration depends on Home Assistant's ffmpeg integration, which the camera uses for still pictures.

## 0.6.0 - 2026-12-29
### Added
- Motion and Person binary sensors, on for 30 seconds after a motion or person message. They are created only on doorbells that report the matching detection; the tested doorbell gets the Motion sensor only.

## 0.5.0 - 2026-12-29
### Removed
- Motion and Person binary sensors, which never fired on the tested doorbell (motion detection was turned off there).

## 0.4.0 - 2026-12-29
### Added
- Motion and Person binary sensors, on for 30 seconds after a motion or person message.
- Last event timestamp sensor, with the message type and code as attributes.

## 0.3.0 - 2026-12-29
### Added
- Doorbell event entity that fires a ring event when the doorbell button is pressed. It comes from the cloud's live notifications (MQTT); the 30-second poll is a fallback.
### Changed
- The integration requires the paho-mqtt package, which Home Assistant installs automatically.

## 0.2.2 - 2026-12-29
### Fixed
- Automatic device discovery found no devices, because signed cloud calls were missing required parameters.

## 0.2.1 - 2026-12-29
### Added
- Integration icon, shown by Home Assistant 2026.3 and later.

## 0.2.0 - 2026-12-29
### Added
- Sign in with the e-mail and password of your Allo app account, with its country and phone code. The password is not stored; only the account token is kept.
- Automatic device discovery after sign-in: pick the doorbell from the list. The serial number is asked for only if no device is listed.
- Home Assistant asks for the password again when the cloud stops accepting the session.
### Removed
- The manual User ID, user token and cloud server host fields.

## 0.1.0 - 2026-12-29
### Added
- First release: a Home Assistant integration for Intelbras Allo doorbells over the Allo cloud.
- Open gate button, which pulses the doorbell's relay. The relay is momentary and there is no open/closed feedback.
- Sensors for Wi-Fi signal, SD card capacity and used space, firmware and IP address.
- Connectivity and Relay enabled binary sensors.
- Device state polled every 30 seconds.
- Setup by entering the user ID, account token, device serial number and cloud server host by hand.
