"""Minimal RFC 6455 server side: handshake key, masked client frames, unmasked server frames."""

import asyncio
import base64
import hashlib
import struct

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_PAYLOAD = 16 * 1024

OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA


class ProtocolError(Exception):
    """The peer broke the framing rules; the connection must close."""


def accept_key(client_key: str) -> str:
    return base64.b64encode(hashlib.sha1(client_key.encode() + GUID).digest()).decode()


def encode(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", 0x80 | opcode, length)
    elif length < 1 << 16:
        header = struct.pack("!BBH", 0x80 | opcode, 126, length)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 127, length)
    return header + payload


async def _length(reader: asyncio.StreamReader, short: int) -> int:
    if short == 126:
        return struct.unpack("!H", await reader.readexactly(2))[0]
    if short == 127:
        return struct.unpack("!Q", await reader.readexactly(8))[0]
    return short


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """Read one complete, unfragmented, masked frame and return (opcode, payload)."""
    first, second = await reader.readexactly(2)
    if not first & 0x80 or first & 0x70:
        raise ProtocolError("fragmented frames and extensions are not supported")
    if not second & 0x80:
        raise ProtocolError("client frames must be masked")
    length = await _length(reader, second & 0x7F)
    if length > MAX_PAYLOAD:
        raise ProtocolError("frame too large")
    mask = await reader.readexactly(4)
    data = await reader.readexactly(length)
    return first & 0x0F, bytes(b ^ mask[i & 3] for i, b in enumerate(data))
