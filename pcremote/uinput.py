"""Raw input_event datagrams to ydotoold (ydotool 1.0.x client protocol)."""

import logging
import socket
import struct
from collections.abc import Iterable

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
SYN_REPORT = 0
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8
BTN_LEFT, BTN_RIGHT = 0x110, 0x111

# struct input_event on 64-bit Linux: struct timeval (2 x long), u16 type, u16 code, s32 value.
INPUT_EVENT = struct.Struct("@llHHi")

log = logging.getLogger(__name__)

Event = tuple[int, int, int]


class Uinput:
    """Sends events to ydotoold, one datagram per event, reconnecting on failure."""

    def __init__(self, socket_path: str) -> None:
        self._path = socket_path
        self._sock: socket.socket | None = None

    def _connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.connect(self._path)
        return sock

    def emit(self, events: Iterable[Event]) -> None:
        """Send the events followed by one SYN_REPORT."""
        payload = [INPUT_EVENT.pack(0, 0, t, c, v) for t, c, v in events]
        payload.append(INPUT_EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0))
        try:
            self._send(payload)
        except OSError as error:
            log.warning("ydotoold send failed (%s), reconnecting", error)
            self.close()
            self._send(payload)

    def _send(self, payload: list[bytes]) -> None:
        if self._sock is None:
            self._sock = self._connect()
        for datagram in payload:
            self._sock.send(datagram)

    def move(self, dx: int, dy: int) -> None:
        self.emit([(EV_REL, REL_X, dx), (EV_REL, REL_Y, dy)])

    def scroll(self, dx: int, dy: int) -> None:
        self.emit([(EV_REL, REL_HWHEEL, dx), (EV_REL, REL_WHEEL, dy)])

    def button(self, code: int, pressed: bool) -> None:
        self.emit([(EV_KEY, code, 1 if pressed else 0)])

    def chord(self, codes: tuple[int, ...]) -> None:
        """Press the keys in order, then release them in reverse."""
        for code in codes:
            self.emit([(EV_KEY, code, 1)])
        for code in reversed(codes):
            self.emit([(EV_KEY, code, 0)])

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
