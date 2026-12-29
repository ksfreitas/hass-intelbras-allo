# Adapted from Ha-CloudEdge-Meari (https://github.com/ajeanney/Ha-CloudEdge-Meari),
# MIT License, Copyright (c) 2026 Anthony Jeanney. See LICENSE in this folder.
"""VVP stream ids advertised by a device record.

Only the parsing needed to pick the SD and HD stream ids is kept: the modern
``bps2`` profiles (direct or from the lowest ``msc`` lens) and the legacy
``vst`` flag and ``bps`` bitmask. Labels and the Auto stream are not needed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

BPS2_STREAM_ID_BASE = 100
LEGACY_STREAM_IDS = range(1, 10)
FALLBACK_SD_STREAM_ID = 1
FALLBACK_HD_STREAM_ID = 0


def stream_ids(record: Mapping[str, Any]) -> dict[str, int]:
    """Return the VVP stream ids of the lowest ("sd") and highest ("hd") profile.

    The record's ``capability`` is a JSON string, or an already decoded dict.
    A legacy capability such as ``{"ver": 32, "caps": {"bps": 34}}`` lists
    profiles 1 (360P) and 5 (1080P), so the result is ``{"sd": 1, "hd": 5}``.
    A missing or invalid capability gets the community default, where stream 0
    is HD and stream 1 is SD: ``{"sd": 1, "hd": 0}``.
    """
    base = BPS2_STREAM_ID_BASE
    try:
        capability = _capability(record)
        caps = _caps(capability)
        profiles = _bps2_profile_ids(caps)
        if not profiles:
            base = 0
            profiles = _legacy_profile_ids(caps)
    except (ValueError, TypeError, KeyError, AttributeError):
        profiles = []
    if not profiles:
        return {"sd": FALLBACK_SD_STREAM_ID, "hd": FALLBACK_HD_STREAM_ID}
    return {"sd": base + min(profiles), "hd": base + max(profiles)}


def _capability(record: Mapping[str, Any]) -> dict[str, Any]:
    raw = record.get("capability", "")
    capability = json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
    return capability if isinstance(capability, dict) else {}


def _caps(capability: dict[str, Any]) -> dict[str, Any]:
    caps = capability.get("caps", {})
    return caps if isinstance(caps, dict) else {}


def _decode_json(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, str) and raw:
        return json.loads(raw)
    return raw if raw not in (None, "") else fallback


def _bps2_profile_ids(caps: dict[str, Any]) -> list[int]:
    """Return profile ids from ``bps2``, else from the lowest-numbered lens."""
    bps2 = _decode_json(caps.get("bps2"), {})
    if not bps2:
        msc = _decode_json(caps.get("msc"), [])
        entries = [entry for entry in msc if isinstance(entry, dict)]
        if entries:
            selected = min(entries, key=lambda entry: int(entry.get("v_id", 0)))
            bps2 = _decode_json(selected.get("bps2"), {})
    if not isinstance(bps2, dict):
        return []
    return sorted(int(key) for key in bps2)


def _legacy_profile_ids(caps: dict[str, Any]) -> list[int]:
    """Return profile ids from the ``vst`` single-stream flag or ``bps`` bits."""
    if int(caps.get("vst", 0) or 0) == 1:
        return [0]
    bps = int(caps.get("bps", 0) or 0)
    return [stream_id for stream_id in LEGACY_STREAM_IDS if bps & (1 << stream_id)]
