"""Tests for the camera quality option and the RTSP stream URL."""

import unittest

import voluptuous as vol

# noinspection PyProtectedMember
from custom_components.intelbras_allo import _stream_url
# noinspection PyProtectedMember
from custom_components.intelbras_allo.config_flow import _video_schema
from custom_components.intelbras_allo.const import (
    CONF_CAMERA_AUDIO,
    CONF_CAMERA_QUALITY,
)


class TestStreamUrl(unittest.TestCase):
    def test_url_ends_with_the_given_quality(self) -> None:
        for quality in ("sd", "hd"):
            with self.subTest(quality=quality):
                self.assertEqual(
                    _stream_url(8654, None, quality),
                    f"rtsp://127.0.0.1:8654/{quality}",
                )

    def test_credentials_are_percent_encoded(self) -> None:
        for quality in ("sd", "hd"):
            with self.subTest(quality=quality):
                self.assertEqual(
                    _stream_url(8654, ("allo", "p@ss/w:rd"), quality),
                    f"rtsp://allo:p%40ss%2Fw%3Ard@127.0.0.1:8654/{quality}",
                )


class TestVideoSchema(unittest.TestCase):
    def test_default_quality_is_sd(self) -> None:
        result = _video_schema({})({})
        self.assertEqual(result[CONF_CAMERA_QUALITY], "sd")

    def test_saved_quality_becomes_the_default(self) -> None:
        result = _video_schema({CONF_CAMERA_QUALITY: "hd"})({})
        self.assertEqual(result[CONF_CAMERA_QUALITY], "hd")

    def test_invalid_quality_is_rejected(self) -> None:
        with self.assertRaises(vol.Invalid):
            _video_schema({})({CONF_CAMERA_QUALITY: "4k"})

    def test_camera_audio_defaults_to_on(self) -> None:
        result = _video_schema({})({})
        self.assertTrue(result[CONF_CAMERA_AUDIO])

    def test_saved_camera_audio_off_is_kept(self) -> None:
        result = _video_schema({CONF_CAMERA_AUDIO: False})({})
        self.assertFalse(result[CONF_CAMERA_AUDIO])


if __name__ == "__main__":
    unittest.main()
