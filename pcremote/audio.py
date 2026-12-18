"""Sends what the PC plays to the phone. A null sink catches it and parec reads it in 10 ms pieces."""

import asyncio
import logging
from asyncio.subprocess import DEVNULL, PIPE

from . import ws

log = logging.getLogger(__name__)

SINK = "pcr_phone"
RATE = 48000
CHANNELS = 2
FRAME_MS = 10
FRAME_BYTES = RATE * CHANNELS * 2 * FRAME_MS // 1000
MAX_BACKLOG_BYTES = FRAME_BYTES * 8
PACTL_TIMEOUT_S = 5


class AudioError(Exception):
    """The sound server refused a request or a tool is missing."""


async def pactl(*args: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec("pactl", *args, stdin=DEVNULL, stdout=PIPE, stderr=PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), PACTL_TIMEOUT_S)
    except (OSError, TimeoutError) as error:
        raise AudioError(f"pactl {args[0]}: {error!r}") from error
    if proc.returncode != 0:
        raise AudioError(f"pactl {args[0]} exited {proc.returncode}: {err.decode(errors='replace').strip()}")
    return out.decode()


def table(listing: str) -> list[list[str]]:
    """Rows of a `pactl list short` answer that have at least an id and a name."""
    return [fields for fields in (line.split("\t") for line in listing.splitlines()) if len(fields) >= 2]


async def move_streams(sink: str, only_from: str | None = None) -> None:
    for fields in table(await pactl("list", "short", "sink-inputs")):
        if only_from is None or fields[1] == only_from:
            await pactl("move-sink-input", fields[0], sink)


class PhoneAudio:
    """One per connection. While on, the PC's output goes to the phone instead of the speakers."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self._previous: str | None = None
        self._capture: asyncio.subprocess.Process | None = None
        self._pump: asyncio.Task | None = None

    async def start(self) -> None:
        if self._capture is not None:
            return
        sinks = await pactl("list", "short", "sinks")
        if SINK not in sinks:
            await pactl("load-module", "module-null-sink", f"sink_name={SINK}", "sink_properties=device.description=Phone")
        default = (await pactl("get-default-sink")).strip()
        self._previous = default if default != SINK else self._other_sink(sinks)
        await pactl("set-default-sink", SINK)
        await move_streams(SINK)
        try:
            self._capture = await asyncio.create_subprocess_exec(
                "parec", f"--device={SINK}.monitor", "--format=s16le", f"--rate={RATE}", f"--channels={CHANNELS}",
                f"--latency-msec={FRAME_MS}", "--raw", stdin=DEVNULL, stdout=PIPE, stderr=DEVNULL)
        except OSError as error:
            await self.stop()
            raise AudioError(f"parec: {error!r}") from error
        self._pump = asyncio.create_task(self._send_frames(self._capture))

    @staticmethod
    def _other_sink(listing: str) -> str | None:
        return next((fields[1] for fields in table(listing) if fields[1] != SINK), None)

    async def _send_frames(self, capture: asyncio.subprocess.Process) -> None:
        transport = self._writer.transport
        try:
            while True:
                frame = await capture.stdout.readexactly(FRAME_BYTES)
                if transport.get_write_buffer_size() <= MAX_BACKLOG_BYTES:
                    self._writer.write(ws.encode(ws.OP_BINARY, frame))
        except (asyncio.IncompleteReadError, ConnectionError):
            log.info("phone sound capture ended")

    async def stop(self) -> None:
        pump, capture, self._pump, self._capture = self._pump, self._capture, None, None
        if pump is not None:
            pump.cancel()
        if capture is not None and capture.returncode is None:
            capture.kill()
            await capture.wait()
        if self._previous is None:
            return
        try:
            await move_streams(self._previous, only_from=await self._sink_index())
            await pactl("set-default-sink", self._previous)
            await self._unload_sink()
        except AudioError as error:
            log.warning("could not restore the PC sound: %s", error)
        self._previous = None

    async def _sink_index(self) -> str:
        for fields in table(await pactl("list", "short", "sinks")):
            if fields[1] == SINK:
                return fields[0]
        return ""

    async def _unload_sink(self) -> None:
        for fields in table(await pactl("list", "short", "modules")):
            if fields[1] == "module-null-sink" and f"sink_name={SINK}" in "\t".join(fields[2:]):
                await pactl("unload-module", fields[0])
