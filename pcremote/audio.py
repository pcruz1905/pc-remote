"""Sends what the PC plays to the phone over WebRTC.

A null sink catches the PC's output, ffmpeg turns it into 10 ms Opus frames and hands them to MediaMTX,
and MediaMTX serves them to the phone. The phone's offer and MediaMTX's answer travel over the WebSocket.
"""

import asyncio
import logging
from asyncio.subprocess import DEVNULL, PIPE

log = logging.getLogger(__name__)

SINK = "pcr_phone"
WHEP_HOST, WHEP_PORT, STREAM = "127.0.0.1", 8889, "pc"
RTSP_URL = f"rtsp://127.0.0.1:8554/{STREAM}"
PACTL_TIMEOUT_S = 5
PUBLISH_WAIT_S = 4
FRAME_MS = 10
FRAME_BYTES = 48000 * 2 * 2 * FRAME_MS // 1000

FFMPEG = ("ffmpeg", "-nostdin", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
          "-f", "pulse", "-fragment_size", str(FRAME_BYTES), "-i", f"{SINK}.monitor", "-ac", "2",
          "-c:a", "libopus", "-application", "lowdelay", "-frame_duration", str(FRAME_MS), "-b:a", "128k",
          "-f", "rtsp", "-rtsp_transport", "tcp", RTSP_URL)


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


async def http(method: str, path: str, body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
    """One request to MediaMTX on this machine."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(WHEP_HOST, WHEP_PORT), PACTL_TIMEOUT_S)
        head = (f"{method} {path} HTTP/1.0\r\nHost: {WHEP_HOST}:{WHEP_PORT}\r\nContent-Type: application/sdp\r\n"
                f"Content-Length: {len(body)}\r\n\r\n")
        writer.write(head.encode() + body)
        raw = await asyncio.wait_for(reader.read(), PACTL_TIMEOUT_S)
        writer.close()
    except (OSError, TimeoutError) as error:
        raise AudioError(f"media server: {error!r}") from error
    header, _, payload = raw.partition(b"\r\n\r\n")
    lines = header.decode("latin-1").split("\r\n")
    fields = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in lines[1:])}
    return int(lines[0].split(" ")[1]), fields, payload


async def recover() -> None:
    """Undo what a stopped or crashed server left behind: a silent default output and a running publisher."""
    stale = await asyncio.create_subprocess_exec("pkill", "-f", f"^ffmpeg .* {RTSP_URL}$", stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL)
    await stale.wait()
    sinks = table(await pactl("list", "short", "sinks"))
    if not any(fields[1] == SINK for fields in sinks):
        return
    real = next((fields[1] for fields in sinks if fields[1] != SINK), None)
    if real is not None:
        await pactl("set-default-sink", real)
        await move_streams(real)
    await PhoneAudio()._unload_sink()


class PhoneAudio:
    """One per connection. While on, the PC's output goes to the phone instead of the speakers."""

    def __init__(self) -> None:
        self._previous: str | None = None
        self._publisher: asyncio.subprocess.Process | None = None
        self._session: str | None = None

    async def start(self, offer: str) -> str:
        """Route the PC's sound to the phone and return the answer to the phone's offer."""
        await self.stop()
        await self._catch_output()
        try:
            self._publisher = await asyncio.create_subprocess_exec(*FFMPEG, stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL)
            return await self._answer(offer)
        except (OSError, AudioError) as error:
            await self.stop()
            raise AudioError(f"could not start the stream: {error!r}") from error

    async def _catch_output(self) -> None:
        sinks = await pactl("list", "short", "sinks")
        if SINK not in sinks:
            await pactl("load-module", "module-null-sink", f"sink_name={SINK}", "sink_properties=device.description=Phone")
        default = (await pactl("get-default-sink")).strip()
        self._previous = default if default != SINK else next((f[1] for f in table(sinks) if f[1] != SINK), None)
        await pactl("set-default-sink", SINK)
        await move_streams(SINK)

    async def _answer(self, offer: str) -> str:
        """The stream only exists once ffmpeg is publishing, so ask until MediaMTX knows it."""
        for _ in range(PUBLISH_WAIT_S * 10):
            status, fields, payload = await http("POST", f"/{STREAM}/whep", offer.encode())
            if status == 201:
                self._session = fields.get("location")
                return payload.decode()
            if status != 404:
                raise AudioError(f"media server answered {status}")
            await asyncio.sleep(0.1)
        raise AudioError("the stream did not appear in time")

    async def stop(self) -> None:
        publisher, session, self._publisher, self._session = self._publisher, self._session, None, None
        if session is not None:
            await self._end_session(session)
        if publisher is not None and publisher.returncode is None:
            publisher.kill()
            await publisher.wait()
        if self._previous is None:
            return
        try:
            await move_streams(self._previous, only_from=await self._sink_index())
            await pactl("set-default-sink", self._previous)
            await self._unload_sink()
        except AudioError as error:
            log.warning("could not restore the PC sound: %s", error)
        self._previous = None

    @staticmethod
    async def _end_session(session: str) -> None:
        try:
            await http("DELETE", session)
        except AudioError as error:
            log.info("the phone's session was already gone: %s", error)

    async def _sink_index(self) -> str:
        for fields in table(await pactl("list", "short", "sinks")):
            if fields[1] == SINK:
                return fields[0]
        return ""

    async def _unload_sink(self) -> None:
        for fields in table(await pactl("list", "short", "modules")):
            if fields[1] == "module-null-sink" and f"sink_name={SINK}" in "\t".join(fields[2:]):
                await pactl("unload-module", fields[0])
