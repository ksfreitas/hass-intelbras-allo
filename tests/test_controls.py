"""Unit tests for night vision support, the night vision select and reboot."""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

from custom_components.intelbras_allo.api import AlloDevice
from custom_components.intelbras_allo.button import AlloRebootButton
from custom_components.intelbras_allo.select import AlloNightVision

SN = "SN-TEST-1"
DEVICE_ID = "4242"


def _coordinator(data: dict | None) -> MagicMock:
    """Build a coordinator stand-in with the shadow data and a fake client."""
    coordinator = MagicMock()
    coordinator.sn = SN
    coordinator.data = data
    coordinator.config_entry.title = "Porta"
    coordinator.client.async_set_dp = AsyncMock()
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


def _option(data: dict | None) -> str | None:
    """Return the current night vision option for the given shadow data."""
    return AlloNightVision(_coordinator(data)).current_option


class TestNightVisionSupport(unittest.TestCase):
    """Night vision is offered when the vendor rule gives mode 1."""

    def test_dnm_one_supports_night_vision(self) -> None:
        self.assertTrue(AlloDevice(DEVICE_ID, {"dnm": 1}).supports_night_vision)

    def test_dnm_two_does_not_support_night_vision(self) -> None:
        self.assertFalse(AlloDevice(DEVICE_ID, {"dnm": 2}).supports_night_vision)

    def test_absent_capability_does_not_support_night_vision(self) -> None:
        self.assertFalse(AlloDevice(DEVICE_ID, {}).supports_night_vision)

    def test_dnm2_bit_overrides_dnm(self) -> None:
        # Bit 1 of dnm2 gives mode 1, whatever dnm says.
        self.assertTrue(
            AlloDevice(DEVICE_ID, {"dnm": 2, "dnm2": 1}).supports_night_vision
        )
        # Bit 2 of dnm2 gives mode 2, which overrides dnm 1.
        self.assertFalse(
            AlloDevice(DEVICE_ID, {"dnm": 1, "dnm2": 2}).supports_night_vision
        )

    def test_last_dnm2_bit_wins(self) -> None:
        # Bits 1 and 2 are both set: bit 2 comes last, so the mode is 2.
        device = AlloDevice(DEVICE_ID, {"dnm": 1, "dnm2": 3})
        self.assertFalse(device.supports_night_vision)


class TestNightVisionOption(unittest.TestCase):
    """The current mode is read from DP 113 of the device shadow."""

    def test_string_values_map_to_options(self) -> None:
        self.assertEqual(_option({"113": "0"}), "auto")
        self.assertEqual(_option({"113": "1"}), "day")
        self.assertEqual(_option({"113": "2"}), "night")

    def test_missing_value_gives_none(self) -> None:
        self.assertIsNone(_option({}))

    def test_no_data_gives_none(self) -> None:
        self.assertIsNone(_option(None))

    def test_garbage_value_gives_none(self) -> None:
        self.assertIsNone(_option({"113": "x"}))


class TestNightVisionWrite(unittest.TestCase):
    """Selecting an option writes its integer to DP 113, then refreshes."""

    def test_each_option_writes_its_integer(self) -> None:
        for option, value in (("auto", 0), ("day", 1), ("night", 2)):
            with self.subTest(option=option):
                coordinator = _coordinator({})
                entity = AlloNightVision(coordinator)
                asyncio.run(entity.async_select_option(option))
                coordinator.client.async_set_dp.assert_awaited_once_with(
                    SN, {"113": value}
                )
                coordinator.async_request_refresh.assert_awaited_once()


class TestRebootButton(unittest.TestCase):
    """Pressing reboot writes the string "1" to DP 800."""

    def test_press_writes_string_one(self) -> None:
        coordinator = _coordinator({})
        asyncio.run(AlloRebootButton(coordinator).async_press())
        coordinator.client.async_set_dp.assert_awaited_once_with(SN, {"800": "1"})


if __name__ == "__main__":
    unittest.main()
