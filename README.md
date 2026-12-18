# PC Remote

Use your phone as a trackpad and keyboard for a Linux PC running Hyprland on
Wayland, over your local Wi-Fi. It is a small PWA served by a Python standard
library server, with no dependencies to install.

| Keys | Apps | Media | Drag |
|---|---|---|---|
| ![Keys panel](docs/keys.png) | ![Apps panel](docs/apps.png) | ![Media panel](docs/media.png) | ![Dragging](docs/drag.png) |

## Features

- **Trackpad.** One finger moves the pointer, with acceleration. A tap is a left
  click, a two-finger tap is a right click, a two-finger drag scrolls, and a long
  press holds the button down to drag.
- **Keyboard.** In Live mode, text is typed into the focused window as you type,
  including autocorrect edits. Turn Live off to type only on send. Keys: Esc, Tab,
  Backspace, Enter and the arrows. Super stays pressed after you tap it, opens the phone's keyboard
  and goes with the next key you press, on the keys or in the box (Super+t, Super+Enter, ...).
- **Apps.** Open Firefox, open kitty, and run a Spotify show/hide script.
- **Media.** Play/pause, next, previous, volume up and down, mute. These are sent
  as real media keys, so your compositor binds handle them (and show their OSD).
- **PC sound on the phone.** One button in Media sends what the PC plays to the phone as a WebRTC
  call (10 ms Opus), so headphones paired to the phone work anywhere in the house. The PC speakers go
  quiet while it is on. The phone's own audio engine does the buffering, so it stays steady on Wi-Fi.
  It needs `ffmpeg`, `pactl` and [MediaMTX](https://github.com/bluenviron/mediamtx).

## Requirements

- Hyprland 0.57+ with the Lua config (`hyprctl dispatch 'hl.dsp.exec_cmd(...)'`)
- `ydotool` 1.0.x, `wtype`, Python 3.11+, systemd
- optional: `qrencode` for a QR code, `ufw` for the firewall rule
- for the phone sound: `ffmpeg`, `pactl` and `mediamtx` (the AUR package builds it from the upstream tag)

## How it works

- Pointer, buttons and keys are written as raw `struct input_event` datagrams to
  the ydotoold socket. That is ydotool 1.0.x's own client protocol
  (`Client/ydotool.c` and `Daemon/ydotoold.c` in v1.0.4). No process is spawned
  per pointer event, and moves are batched once per animation frame.
- Text goes through `wtype`, which types any Unicode text on Wayland whatever the
  keyboard layout. `ydotool type` assumes a US layout and mangles accents.
- The phone keeps one WebSocket open and shows its round-trip time.

## Install

```sh
git clone https://github.com/pcruz1905/pc-remote && cd pc-remote
scripts/install.sh
```

The script installs and starts:

- `ydotoold.service`, a system unit that runs as root and creates the socket in
  your runtime directory, owned by you, mode 600. It runs while you are logged in.
- `pc-remote.service`, a user unit that starts with the graphical session.
- a ufw rule for port 8765 from your local subnet only, if ufw is active.

It ends by printing the pairing link and QR code.

Settings, all optional, as environment variables of the user unit:

| Variable | Default |
|---|---|
| `PCR_PORT` | `8765` |
| `PCR_SPOTIFY_TOGGLE` | `~/.local/bin/spotify-toggle` |
| `YDOTOOL_SOCKET` | `/run/user/$UID/.ydotool_socket` |

## Pair your phone

```sh
python3 -m pcremote pair     # from the repo root
```

Scan the QR code, or open the link, in Safari on the iPhone. Then tap
Share > Add to Home Screen. The app remembers the token.

The token is stored in `~/.config/pc-remote/token` (mode 600). To unpair every
phone, delete that file and run `systemctl --user restart pc-remote`.

## Security model

- The server listens only on the PC's private LAN address, never on all
  interfaces, and refuses to start on a public address. Do not tunnel it or
  forward the port.
- Every HTTP and WebSocket request needs the 256-bit pairing token (in the `t`
  query parameter or an `HttpOnly`, `SameSite=Strict` cookie), compared in
  constant time. Without it the answer is 401. Repeated failures from one
  address get 429.
- The `Host` header must be the app's own address, and a WebSocket whose
  `Origin` is not the app's own is refused with 403.
- The client can only ask for a fixed set of actions (`pcremote/commands.py`).
  Each message is parsed into a typed, bounded command, and anything else is
  dropped. No command line ever comes from the client.
- The page is plain HTTP on your LAN, so anyone who can read your Wi-Fi traffic
  could read the token. Use it on a network you trust.

## Development

```sh
python3 -m pcremote serve     # what the service runs
python3 scripts/e2e.py        # end-to-end checks; --apps also opens and closes Firefox and kitty
```

`scripts/e2e.py` sends keys and clicks only into a throwaway kitty window it
opens itself, and aborts if any other window has focus. `scripts/screenshots.mjs`
renders `docs/` at an iPhone viewport with a mocked WebSocket.

## Credits

The dot-matrix font is [Doto](https://github.com/oliverlalan/Doto), under the
SIL Open Font License 1.1 (`docs/OFL-Doto.txt`), served locally. The icon and
everything else here are original.

## License

MIT. The Doto font is under the SIL Open Font License (see docs/OFL-Doto.txt).
