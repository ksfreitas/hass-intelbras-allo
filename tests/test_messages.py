"""Unit tests for the newest-message reads and the message-to-event logic."""

import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from custom_components.intelbras_allo.api import (
    AlloAuthError,
    AlloDevice,
    AlloError,
    AlloMessage,
    MeariAlloClient,
)
from custom_components.intelbras_allo.const import RING_CROSS_SOURCE_SECONDS
from custom_components.intelbras_allo.coordinator import AlloCoordinator

SN = "SN-TEST-1"
DEVICE_ID = "4242"
FIRST_TIME = "20261229100000"
LATER_TIME = "20261229100500"


class TestLatestMessage(unittest.TestCase):
    """Read the newest message of one device from the latest-list answer."""

    def setUp(self) -> None:
        self.client = MeariAlloClient(
            None, "apis-us-west.cloudedge360.com", "1001", "tok-secret-123"
        )

    def _read(self, answer: dict) -> AlloMessage | None:
        """Run one latest-message read with the signed call mocked."""
        fake = AsyncMock(return_value=answer)
        with patch.object(self.client, "_async_signed", fake):
            result = asyncio.run(self.client.async_get_latest_message(DEVICE_ID))
        fake.assert_awaited_once_with("GET", "/v2/app/msg/alert/latest/list")
        return result

    def test_returns_the_message_of_the_device(self) -> None:
        item = {"deviceID": 4242, "imageAlertType": 3, "devLocalTime": FIRST_TIME}
        message = self._read({"resultCode": "1000", "device": [item]})
        self.assertEqual(message, AlloMessage(code=3, time=FIRST_TIME))

    def test_picks_the_matching_device_among_several(self) -> None:
        devices = [
            {"deviceID": 7, "imageAlertType": 1, "devLocalTime": FIRST_TIME},
            {"deviceID": 4242, "imageAlertType": 3, "devLocalTime": LATER_TIME},
        ]
        message = self._read({"resultCode": "1000", "device": devices})
        self.assertEqual(message, AlloMessage(code=3, time=LATER_TIME))

    def test_other_device_gives_none(self) -> None:
        item = {"deviceID": 7, "imageAlertType": 3, "devLocalTime": FIRST_TIME}
        self.assertIsNone(self._read({"resultCode": "1000", "device": [item]}))

    def test_missing_fields_give_none(self) -> None:
        item = {"deviceID": 4242, "imageAlertType": 3}
        self.assertIsNone(self._read({"resultCode": "1000", "device": [item]}))

    def test_invalid_field_types_give_none(self) -> None:
        item = {"deviceID": 4242, "imageAlertType": "3", "devLocalTime": FIRST_TIME}
        self.assertIsNone(self._read({"resultCode": "1000", "device": [item]}))

    def test_answer_without_device_list_gives_none(self) -> None:
        self.assertIsNone(self._read({"resultCode": "1000"}))

    def test_refused_code_raises(self) -> None:
        with self.assertRaises(AlloError):
            self._read({"resultCode": "1234"})

    def test_auth_code_raises_auth_error(self) -> None:
        with self.assertRaises(AlloAuthError):
            self._read({"resultCode": "1002"})


class TestDevice(unittest.TestCase):
    """Find the doorbell's record by its serial number in the device list."""

    def setUp(self) -> None:
        self.client = MeariAlloClient(
            None, "apis-us-west.cloudedge360.com", "1001", "tok-secret-123"
        )

    def _find(self, answer: dict) -> AlloDevice | None:
        """Run one device lookup with the signed call mocked."""
        fake = AsyncMock(return_value=answer)
        with patch.object(self.client, "_async_signed", fake):
            result = asyncio.run(self.client.async_get_device(SN))
        fake.assert_awaited_once_with(
            "POST", "/v1/app/device/info/get", {"funSwitch": "1"}
        )
        return result

    def test_finds_device_in_nested_answer(self) -> None:
        answer = {"result": {"homes": [{"devices": [{"snNum": SN, "deviceID": 4242}]}]}}
        self.assertEqual(self._find(answer).device_id, DEVICE_ID)

    def test_capability_string_is_parsed(self) -> None:
        capability = '{"ver":32,"caps":{"md":1,"pir":0,"pdt":0}}'
        record = {"snNum": SN, "deviceID": 4242, "capability": capability}
        device = self._find({"result": {"devices": [record]}})
        self.assertEqual(device.capabilities, {"md": 1, "pir": 0, "pdt": 0, "ver": 32})

    def test_invalid_capability_string_gives_no_capabilities(self) -> None:
        record = {"snNum": SN, "deviceID": 4242, "capability": "not json"}
        device = self._find({"result": {"devices": [record]}})
        self.assertEqual(device.capabilities, {})

    def test_other_serial_gives_none(self) -> None:
        answer = {"result": {"devices": [{"snNum": "SN-TEST-2", "deviceID": 7}]}}
        self.assertIsNone(self._find(answer))

    def test_device_without_device_id_is_skipped(self) -> None:
        self.assertIsNone(self._find({"devices": [{"snNum": SN}]}))

    def test_auth_code_raises_auth_error(self) -> None:
        with self.assertRaises(AlloAuthError):
            self._find({"resultCode": "1023"})


class TestSupport(unittest.TestCase):
    """Derive motion and person support from the capability numbers."""

    def test_video_motion_without_person(self) -> None:
        device = AlloDevice(DEVICE_ID, {"md": 1, "pir": 0, "pdt": 0, "ver": 32})
        self.assertTrue(device.supports_motion)
        self.assertFalse(device.supports_person)

    def test_infrared_sensor_gives_motion(self) -> None:
        self.assertTrue(AlloDevice(DEVICE_ID, {"pir": 1}).supports_motion)

    def test_empty_capabilities_support_neither(self) -> None:
        device = AlloDevice(DEVICE_ID, {})
        self.assertFalse(device.supports_motion)
        self.assertFalse(device.supports_person)

    def test_person_shape_gives_person(self) -> None:
        self.assertTrue(AlloDevice(DEVICE_ID, {"pdt": 1, "ver": 32}).supports_person)

    def test_person_shape_needs_firmware_12(self) -> None:
        self.assertFalse(AlloDevice(DEVICE_ID, {"pdt": 1, "ver": 11}).supports_person)

    def test_ai_type_gives_person(self) -> None:
        self.assertTrue(AlloDevice(DEVICE_ID, {"idt": 2}).supports_person)

    def test_negative_values_count_as_zero(self) -> None:
        device = AlloDevice(DEVICE_ID, {"pdt": -1, "idt": -1, "ver": 32})
        self.assertFalse(device.supports_person)


def _coordinator() -> AlloCoordinator:
    """Build a coordinator without Home Assistant, with only the state under test."""
    coordinator = AlloCoordinator.__new__(AlloCoordinator)
    coordinator.last_message = None
    coordinator._baseline_done = False
    coordinator._event_listeners = []
    coordinator._push_ring_at = None
    return coordinator


class TestProcessMessage(unittest.TestCase):
    """Only messages newer than the first poll become events, once each."""

    def setUp(self) -> None:
        self.coordinator = _coordinator()
        self.events: list[str] = []
        self.coordinator.add_event_listener(self.events.append)

    def test_first_message_is_the_baseline(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.assertEqual(self.events, [])
        self.assertEqual(
            self.coordinator.last_message, AlloMessage(code=3, time=FIRST_TIME)
        )

    def test_older_or_equal_message_emits_nothing(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=LATER_TIME))
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._process_message(AlloMessage(code=3, time=LATER_TIME))
        self.assertEqual(self.events, [])
        self.assertEqual(self.coordinator.last_message.time, LATER_TIME)

    def test_none_message_emits_nothing(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._process_message(None)
        self.assertEqual(self.events, [])

    def test_newer_visitor_emits_visitor(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._process_message(AlloMessage(code=3, time=LATER_TIME))
        self.assertEqual(self.events, ["visitor"])

    def test_newer_pir_emits_motion(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._process_message(AlloMessage(code=2, time=LATER_TIME))
        self.assertEqual(self.events, ["motion"])

    def test_unknown_code_emits_other(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._process_message(AlloMessage(code=99, time=LATER_TIME))
        self.assertEqual(self.events, ["other"])

    def test_visitor_right_after_push_ring_is_not_emitted_twice(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._handle_push_ring()
        self.coordinator._process_message(AlloMessage(code=3, time=LATER_TIME))
        self.assertEqual(self.events, ["visitor"])

    def test_motion_right_after_push_ring_is_still_emitted(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        self.coordinator._handle_push_ring()
        self.coordinator._process_message(AlloMessage(code=2, time=LATER_TIME))
        self.assertEqual(self.events, ["visitor", "motion"])

    def test_visitor_after_the_ring_window_is_emitted(self) -> None:
        self.coordinator._process_message(AlloMessage(code=3, time=FIRST_TIME))
        expired = time.monotonic() - RING_CROSS_SOURCE_SECONDS - 1
        self.coordinator._push_ring_at = expired
        self.coordinator._process_message(AlloMessage(code=3, time=LATER_TIME))
        self.assertEqual(self.events, ["visitor"])


if __name__ == "__main__":
    unittest.main()
