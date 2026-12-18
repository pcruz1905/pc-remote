"""Carries out parsed commands. Pointer and keys go to ydotoold; text goes through wtype."""

import asyncio
import logging
import os
from pathlib import Path

from .commands import AppName, Click, Command, Hold, Key, Launch, Move, Ping, Scroll, Type
from .uinput import Uinput

log = logging.getLogger(__name__)

PROCESS_TIMEOUT_S = 10
SPOTIFY_TOGGLE = Path(os.environ.get("PCR_SPOTIFY_TOGGLE", Path.home() / ".local/bin/spotify-toggle"))

LAUNCH_ARGV: dict[AppName, tuple[str, ...]] = {
    "firefox": ("hyprctl", "dispatch", 'hl.dsp.exec_cmd("firefox")'),
    "kitty": ("hyprctl", "dispatch", 'hl.dsp.exec_cmd("kitty")'),
    "spotify": (str(SPOTIFY_TOGGLE),),
    "sync": ("systemctl", "--user", "start", "--no-block", "music-sync.service"),
}


def wtype_argv(command: Type) -> list[str]:
    argv = ["wtype"]
    for _ in range(command.backspaces):
        argv += ["-k", "BackSpace"]
    if command.text:
        argv += ["--", command.text]
    return argv


async def run(argv: list[str] | tuple[str, ...]) -> None:
    """Run a fixed program without a shell, logging a failure instead of raising it."""
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), PROCESS_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        log.warning("%s timed out", argv[0])
        return
    if proc.returncode != 0:
        log.warning("%s exited %s: %s", argv[0], proc.returncode, stderr.decode(errors="replace").strip())


class Executor:
    """One per server. Keyboard work is serialised so text and keys land in order."""

    def __init__(self, uinput: Uinput) -> None:
        self._uinput = uinput
        self._keyboard = asyncio.Lock()

    async def execute(self, command: Command, held: set[int]) -> dict | None:
        """Perform the command; return a reply for the client when there is one."""
        match command:
            case Move(dx, dy):
                self._uinput.move(dx, dy)
            case Scroll(dx, dy):
                self._uinput.scroll(dx, dy)
            case Click(button):
                self._uinput.button(button, True)
                self._uinput.button(button, False)
            case Hold(button, pressed):
                self._uinput.button(button, pressed)
                (held.add if pressed else held.discard)(button)
            case Key(codes):
                async with self._keyboard:
                    self._uinput.chord(codes)
            case Type():
                async with self._keyboard:
                    await run(wtype_argv(command))
            case Launch(app):
                asyncio.create_task(run(LAUNCH_ARGV[app]))
            case Ping(ping_id):
                return {"k": "pong", "id": ping_id}
        return None

    def release(self, held: set[int]) -> None:
        """Let go of any button a client left pressed."""
        for button in held:
            self._uinput.button(button, False)
