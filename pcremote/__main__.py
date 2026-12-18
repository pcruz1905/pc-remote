"""pc-remote: `serve` runs the server, `pair` prints the pairing link and QR code."""

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys

from . import audio, auth
from .executor import Executor
from .network import Endpoint, NoLanAddress, endpoint, lan_ip
from .server import App
from .uinput import Uinput

log = logging.getLogger("pcremote")

YDOTOOL_SOCKET = os.environ.get("YDOTOOL_SOCKET", f"/run/user/{os.getuid()}/.ydotool_socket")
ADDRESS_CHECK_S = 15


def pair() -> None:
    token, _ = auth.load_or_create_token()
    url = f"{endpoint().url}?t={token}"
    print("Open this on your iPhone (same Wi-Fi), then Share > Add to Home Screen:\n")
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8", "-m", "2", url], check=True)
    print(url)
    print(f"\nThe token lives in {auth.TOKEN_PATH} (mode 600). Delete it and restart to re-pair.")


async def watch_address(current: Endpoint, stop: asyncio.Event) -> None:
    """Stop the server when the LAN address changes, so systemd restarts it on the new one."""
    while not stop.is_set():
        await asyncio.sleep(ADDRESS_CHECK_S)
        try:
            ip = lan_ip()
        except (NoLanAddress, OSError):
            ip = None
        if ip != current.ip:
            log.warning("LAN address changed from %s to %s, restarting", current.ip, ip)
            stop.set()


async def recover_sound() -> None:
    try:
        await audio.recover()
    except audio.AudioError as error:
        log.warning("could not restore the PC sound: %s", error)


async def serve() -> int:
    current = endpoint()
    token, created = auth.load_or_create_token()
    if created:
        log.info("created a new pairing token; run `python3 -m pcremote pair` in the repo to show the link")
    await recover_sound()
    app = App(current, token, Executor(Uinput(YDOTOOL_SOCKET)))
    server = await asyncio.start_server(app.handle, current.ip, current.port, limit=8192)
    log.info("listening on %s", current.url)
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    watcher = asyncio.create_task(watch_address(current, stop))
    await stop.wait()
    watcher.cancel()
    server.close()
    await recover_sound()
    return 1


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    command = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if command == "pair":
        pair()
        return 0
    if command == "serve":
        try:
            return asyncio.run(serve())
        except (NoLanAddress, OSError) as error:
            log.error("could not start (no LAN address yet, or port busy): %r", error)
            return 1
    print("usage: python -m pcremote [serve|pair]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
