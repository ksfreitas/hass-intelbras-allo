"""Media units delivered by the legacy PPCS stream."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MediaFrame:
    """One media unit from the doorbell.

    kind is "video" (data is one Annex-B H.264 access unit) or "audio"
    (data is G.711 mu-law, 8 kHz, mono).
    """

    kind: str
    data: bytes
    timestamp_ms: int
    keyframe: bool = False
