"""HTTP and WebSocket front door. Every request must carry the pairing token."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import auth, ws
from .audio import AudioError, PhoneAudio
from .commands import Key, PhoneSound, Type, parse
from .executor import Executor
from .network import Endpoint

log = logging.getLogger(__name__)

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_HEADER = 8192
MAX_MESSAGES_PER_S = 400
IDLE_TIMEOUT_S = 6
COOKIE_MAX_AGE_S = 365 * 24 * 3600

STATIC = {
    "/app.css": "text/css; charset=utf-8",
    "/app.js": "text/javascript; charset=utf-8",
    "/doto.woff2": "font/woff2",
    "/icon.png": "image/png",
    "/icon.svg": "image/svg+xml",
}

STATUS = {101: "Switching Protocols", 200: "OK", 400: "Bad Request", 401: "Unauthorized",
          403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 421: "Misdirected Request",
          429: "Too Many Requests"}

BASE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def logged_path(path: str) -> str:
    """A path safe to log: only known routes are written, so a token in a malformed URL never is."""
    return path if path in STATIC or path in ("/", "/ws", "/manifest.webmanifest") else "<other>"


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    peer: str


async def read_request(reader: asyncio.StreamReader, peer: str) -> Request | None:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        return None
    headers = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    url = urlsplit(parts[1])
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    return Request(parts[0], url.path, query, headers, peer)


def response(status: int, headers: dict[str, str], body: bytes = b"") -> bytes:
    merged = {**BASE_HEADERS, **headers, "Content-Length": str(len(body)), "Connection": "close"}
    head = f"HTTP/1.1 {status} {STATUS[status]}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in merged.items())
    return head.encode("latin-1") + b"\r\n" + body


def upgrade_response(accept: str) -> bytes:
    return (f"HTTP/1.1 101 {STATUS[101]}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode()


def page_csp(host: str) -> str:
    return ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
            f"manifest-src 'self'; connect-src 'self' ws://{host}; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


class App:
    def __init__(self, endpoint: Endpoint, token: str, executor: Executor) -> None:
        self._endpoint = endpoint
        self._token = token
        self._executor = executor
        self._limiter = auth.FailureLimiter()
        self._unauthorized = (WEB / "unpaired.html").read_bytes()
        self._tasks: set[asyncio.Task] = set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")[0]
        try:
            request = await asyncio.wait_for(read_request(reader, peer), 10)
            if request is None:
                writer.write(response(400, {}))
            else:
                await self._route(request, reader, writer)
            await writer.drain()
        except (ConnectionError, TimeoutError, asyncio.IncompleteReadError) as error:
            log.debug("connection from %s ended: %r", peer, error)
        finally:
            writer.close()

    def _presented_token(self, request: Request) -> str | None:
        return request.query.get("t") or auth.cookie_value(request.headers.get("cookie"))

    async def _route(self, request: Request, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if request.headers.get("host") not in self._endpoint.hosts:
            writer.write(response(421, {}))
            return
        if self._limiter.is_blocked(request.peer):
            writer.write(response(429, {"Retry-After": str(auth.FAILURE_WINDOW_S)}))
            return
        if not auth.matches(self._presented_token(request), self._token):
            self._limiter.record(request.peer)
            log.info("401 %s %s from %s", request.method, logged_path(request.path), request.peer)
            writer.write(response(401, {"Content-Type": "text/html; charset=utf-8"}, self._unauthorized))
            return
        if request.method != "GET":
            writer.write(response(405, {"Allow": "GET"}))
            return
        if request.path == "/ws":
            await self._websocket(request, reader, writer)
            return
        writer.write(self._static(request))

    def _static(self, request: Request) -> bytes:
        if request.path == "/":
            return self._index(request)
        if request.path == "/manifest.webmanifest":
            return response(200, {"Content-Type": "application/manifest+json"}, self._manifest())
        content_type = STATIC.get(request.path)
        if content_type is None:
            return response(404, {})
        return response(200, {"Content-Type": content_type}, (WEB / request.path.lstrip("/")).read_bytes())

    def _index(self, request: Request) -> bytes:
        body = (WEB / "index.html").read_text().replace("{{T}}", self._token).encode()
        cookie = f"{auth.COOKIE}={self._token}; Path=/; Max-Age={COOKIE_MAX_AGE_S}; HttpOnly; SameSite=Strict"
        return response(200, {"Content-Type": "text/html; charset=utf-8", "Set-Cookie": cookie,
                              "Content-Security-Policy": page_csp(request.headers["host"])}, body)

    def _manifest(self) -> bytes:
        icons = [{"src": f"/icon.png?t={self._token}", "sizes": "512x512", "type": "image/png"}]
        return json.dumps({
            "name": "PC Remote", "short_name": "PC Remote", "start_url": f"/?t={self._token}",
            "scope": "/", "display": "standalone", "orientation": "portrait",
            "background_color": "#000000", "theme_color": "#000000", "icons": icons,
        }).encode()

    async def _websocket(self, request: Request, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        key = request.headers.get("sec-websocket-key")
        if request.headers.get("origin") not in self._endpoint.origins:
            log.warning("refused websocket from %s with origin %r", request.peer, request.headers.get("origin"))
            writer.write(response(403, {}))
            return
        if key is None or request.headers.get("upgrade", "").lower() != "websocket":
            writer.write(response(400, {}))
            return
        writer.write(upgrade_response(ws.accept_key(key)))
        await writer.drain()
        log.info("websocket open from %s", request.peer)
        await self._session(reader, writer)
        log.info("websocket closed from %s", request.peer)

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held: set[int] = set()
        sound = PhoneAudio()
        window_start, count = time.monotonic(), 0
        try:
            while True:
                opcode, payload = await asyncio.wait_for(ws.read_frame(reader), IDLE_TIMEOUT_S)
                if opcode == ws.OP_CLOSE:
                    writer.write(ws.encode(ws.OP_CLOSE, payload[:2]))
                    return
                if opcode == ws.OP_PING:
                    writer.write(ws.encode(ws.OP_PONG, payload))
                    continue
                if opcode != ws.OP_TEXT:
                    continue
                now = time.monotonic()
                if now - window_start >= 1:
                    window_start, count = now, 0
                count += 1
                if count <= MAX_MESSAGES_PER_S:
                    await self._dispatch(payload, held, writer, sound)
        except ws.ProtocolError as error:
            log.warning("websocket protocol error: %s", error)
        except TimeoutError:
            log.info("websocket idle for %ss, closing", IDLE_TIMEOUT_S)
        finally:
            self._executor.release(held)
            await sound.stop()

    def _keyboard_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and isinstance(task.exception(), OSError):
            log.error("keyboard input failed: %s", task.exception())
        elif not task.cancelled() and task.exception() is not None:
            raise task.exception()

    async def _phone_sound(self, command: PhoneSound, sound: PhoneAudio, writer: asyncio.StreamWriter) -> None:
        try:
            if command.offer is None:
                await sound.stop()
                reply = {"k": "audio", "on": False}
            else:
                reply = {"k": "audio", "on": True, "answer": await sound.start(command.offer)}
        except AudioError as error:
            log.error("phone sound failed: %s", error)
            reply = {"k": "err", "m": "Could not capture the PC sound"}
        writer.write(ws.encode(ws.OP_TEXT, json.dumps(reply).encode()))

    async def _dispatch(self, payload: bytes, held: set[int], writer: asyncio.StreamWriter, sound: PhoneAudio) -> None:
        command = parse(payload.decode("utf-8", errors="replace"))
        if command is None:
            log.debug("ignored message %r", payload[:80])
            return
        if isinstance(command, PhoneSound):
            await self._phone_sound(command, sound, writer)
            return
        if isinstance(command, (Key, Type)):
            task = asyncio.create_task(self._executor.execute(command, held))
            self._tasks.add(task)
            task.add_done_callback(self._keyboard_done)
            return
        try:
            reply = await self._executor.execute(command, held)
        except OSError as error:
            log.error("input device unavailable: %s", error)
            reply = {"k": "err", "m": "Input service is not running"}
        if reply is not None:
            writer.write(ws.encode(ws.OP_TEXT, json.dumps(reply).encode()))
