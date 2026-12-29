# Adapted from Ha-CloudEdge-Meari (https://github.com/ajeanney/Ha-CloudEdge-Meari),
# MIT License, Copyright (c) 2026 Anthony Jeanney. See LICENSE in this folder.
"""VVP command packets for the legacy PPCS live stream.

Only the 60-byte layout that PPCS channel 0 carries is kept. The licence id
and the MsgSvr/TURN companions are left out, as the PPCS path never sends them.
"""

from __future__ import annotations

import hashlib
import struct

VVP_MAGIC = 0x56565099
VVP_CMD_START_LIVE = 0x11FF
VVP_CMD_STOP = 0x12FF
VVP_CMD_HEARTBEAT = 0x888E
VVP_HEADER_SIZE = 60
VVP_PARAM = 8
VVP_AUTH_USER = "admin"
VVP_AUTH_SERVICE = "meari.p2p.ppcs"


def build_vvp_auth_md5(host_key: str, seq: int, cmd: int, param: int) -> str:
    """Return the 32-character hex digest that authenticates one VVP packet.

    The password is the host key in full when it is longer than 32 characters,
    otherwise its first 16 characters, as in the community code.
    """
    password = host_key if len(host_key) > 32 else host_key[:16]
    parts = [
        VVP_AUTH_USER,
        password,
        str(VVP_MAGIC),
        str(seq),
        str(cmd),
        str(param),
        VVP_AUTH_SERVICE,
    ]
    digest = hashlib.md5("|".join(parts).encode(), usedforsecurity=False)
    return digest.hexdigest()


def build_vvp_packet(
    cmd: int,
    seq: int,
    host_key: str,
    *,
    stream_id: int = 0,
    stream_flag: int = 0,
) -> bytes:
    """Build one 60-byte VVP command packet for PPCS channel 0."""
    auth = build_vvp_auth_md5(host_key, seq, cmd, VVP_PARAM)
    pkt = bytearray(VVP_HEADER_SIZE)
    struct.pack_into(">I", pkt, 0x00, VVP_MAGIC)
    struct.pack_into(">I", pkt, 0x04, 1)
    struct.pack_into(">I", pkt, 0x08, seq)
    struct.pack_into(">I", pkt, 0x0C, cmd)
    pkt[0x10:0x30] = auth.encode("ascii")
    struct.pack_into(">I", pkt, 0x30, VVP_PARAM)
    # 0x34..0x37 is the channel field, which stays zero on this path.
    pkt[0x38] = stream_id & 0xFF
    pkt[0x39] = stream_flag & 0xFF
    return bytes(pkt)
