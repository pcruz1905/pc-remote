"""Client messages, parsed once at the WebSocket boundary into a closed set of commands."""

import json
from dataclasses import dataclass
from typing import Literal

from .uinput import BTN_LEFT, BTN_RIGHT

MAX_MOVE = 400
MAX_SCROLL = 20
MAX_TEXT = 2000
MAX_SDP = 12000

KEY_CHORDS: dict[str, tuple[int, ...]] = {
    "enter": (28,),
    "backspace": (14,),
    "esc": (1,),
    "tab": (15,),
    "up": (103,),
    "down": (108,),
    "left": (105,),
    "right": (106,),
    "back": (56, 105),
    "forward": (56, 106),
    "ws-next": (125, 29, 106),
    "ws-prev": (125, 29, 105),
    "play": (164,),
    "next": (163,),
    "prev": (165,),
    "volup": (115,),
    "voldown": (114,),
    "mute": (113,),
}

SUPER = 125
LETTER_CODES = dict(zip("qwertyuiop", range(16, 26))) | dict(zip("asdfghjkl", range(30, 39))) | dict(zip("zxcvbnm", range(44, 51)))
DIGIT_CODES = dict(zip("1234567890", range(2, 12)))
PUNCTUATION_CODES = {"-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40, "`": 41, "\\": 43, ",": 51, ".": 52, "/": 53}
NAMED_CODES = {"space": 57, "enter": 28, "tab": 15, "esc": 1, "backspace": 14, "up": 103, "down": 108, "left": 105, "right": 106}
# Keys that can follow Super. A letter or symbol is named by the character itself.
SUPER_PARTNERS: dict[str, int] = LETTER_CODES | DIGIT_CODES | PUNCTUATION_CODES | NAMED_CODES

BUTTONS = {"l": BTN_LEFT, "r": BTN_RIGHT}

AppName = Literal["firefox", "kitty", "spotify"]
APPS: tuple[AppName, ...] = ("firefox", "kitty", "spotify")


@dataclass(frozen=True)
class Move:
    dx: int
    dy: int


@dataclass(frozen=True)
class Scroll:
    dx: int
    dy: int


@dataclass(frozen=True)
class Click:
    button: int


@dataclass(frozen=True)
class Hold:
    button: int
    pressed: bool


@dataclass(frozen=True)
class Key:
    codes: tuple[int, ...]


@dataclass(frozen=True)
class Type:
    backspaces: int
    text: str


@dataclass(frozen=True)
class Launch:
    app: AppName


@dataclass(frozen=True)
class Ping:
    id: int


@dataclass(frozen=True)
class PhoneSound:
    offer: str | None


Command = Move | Scroll | Click | Hold | Key | Type | Launch | Ping
Message = Command | PhoneSound


def _int(value: object, bound: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or abs(value) > bound:
        return None
    return value


def _pair(msg: dict, bound: int) -> tuple[int, int] | None:
    x, y = _int(msg.get("x"), bound), _int(msg.get("y"), bound)
    return None if x is None or y is None else (x, y)


def _parse_type(msg: dict) -> Type | None:
    backspaces, text = _int(msg.get("bs", 0), MAX_TEXT), msg.get("s", "")
    if backspaces is None or backspaces < 0 or not isinstance(text, str) or len(text) > MAX_TEXT:
        return None
    if "\x00" in text or (backspaces == 0 and text == ""):
        return None
    return Type(backspaces, text)


def parse(raw: str) -> Message | None:
    """Return the command a message encodes, or None when it is not one we accept."""
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict):
        return None
    match msg.get("k"):
        case "m":
            pair = _pair(msg, MAX_MOVE)
            return None if pair is None else Move(*pair)
        case "s":
            pair = _pair(msg, MAX_SCROLL)
            return None if pair is None else Scroll(*pair)
        case "c" if msg.get("b") in BUTTONS:
            return Click(BUTTONS[msg["b"]])
        case "d" if msg.get("b") in BUTTONS and isinstance(msg.get("on"), bool):
            return Hold(BUTTONS[msg["b"]], msg["on"])
        case "key" if msg.get("n") in KEY_CHORDS:
            return Key(KEY_CHORDS[msg["n"]])
        case "super" if msg.get("n") in SUPER_PARTNERS:
            return Key((SUPER, SUPER_PARTNERS[msg["n"]]))
        case "type":
            return _parse_type(msg)
        case "app" if msg.get("n") in APPS:
            return Launch(msg["n"])
        case "audio" if msg.get("on") is False:
            return PhoneSound(None)
        case "audio" if msg.get("on") is True and isinstance(msg.get("offer"), str) and len(msg["offer"]) <= MAX_SDP:
            return PhoneSound(msg["offer"])
        case "ping":
            ping_id = _int(msg.get("id"), 2**31)
            return None if ping_id is None else Ping(ping_id)
    return None
