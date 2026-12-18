"""End-to-end check against the running service. Sends input only into its own test window.

Run from the repo root: python3 scripts/e2e.py
"""

import base64
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pcremote.auth import TOKEN_PATH  # noqa: E402
from pcremote.network import endpoint  # noqa: E402

EP = endpoint()
HOST = f"{EP.ip}:{EP.port}"
ORIGIN = f"http://{HOST}"
TOKEN = TOKEN_PATH.read_text().strip()
SCRATCH = Path(os.environ.get("PCR_SCRATCH", Path(tempfile.gettempdir()) / "pc-remote-e2e"))
TEST_CLASS = "pcremote-test"
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name)


def hypr(*args: str) -> str:
    return subprocess.run(["hyprctl", *args], capture_output=True, text=True, check=True).stdout


def clients() -> list[dict]:
    return json.loads(hypr("clients", "-j"))


def active_class() -> str:
    return json.loads(hypr("activewindow", "-j")).get("class", "")


def cursor() -> tuple[int, int]:
    x, y = hypr("cursorpos").strip().split(",")
    return int(x), int(y)


def http_get(path: str, headers: dict[str, str] | None = None) -> int:
    conn = http.client.HTTPConnection(EP.ip, EP.port, timeout=5)
    conn.request("GET", path, headers={"Host": HOST, **(headers or {})})
    status = conn.getresponse().status
    conn.close()
    return status


class Ws:
    def __init__(self, query: str, origin: str = ORIGIN) -> None:
        self.sock = socket.create_connection((EP.ip, EP.port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /ws{query} HTTP/1.1\r\nHost: {HOST}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           f"Origin: {origin}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1024)
            if not chunk:
                break
            head += chunk
        self.status = int(head.split(b" ")[1]) if head else 0

    def send(self, msg: dict) -> None:
        data = json.dumps(msg).encode()
        mask = os.urandom(4)
        header = struct.pack("!BB", 0x81, 0x80 | len(data)) if len(data) < 126 else \
            struct.pack("!BBH", 0x81, 0xFE, len(data))
        self.sock.sendall(header + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def recv(self) -> dict:
        return json.loads(self.recv_frame()[1])

    def recv_exact(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("socket closed")
            data += chunk
        return data

    def recv_frame(self) -> tuple[int, bytes]:
        first, second = self.recv_exact(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self.recv_exact(2))[0]
        return first & 0x0F, self.recv_exact(length)

    def close(self) -> None:
        self.sock.close()


def open_test_window(out: Path) -> str:
    out.unlink(missing_ok=True)
    hypr("dispatch", f"hl.dsp.exec_cmd(\"kitty --class {TEST_CLASS} -e sh -c 'stty -echo; cat > {out}'\")")
    for _ in range(50):
        addr = next((c["address"] for c in clients() if c["class"] == TEST_CLASS), None)
        if addr:
            hypr("dispatch", f'hl.dsp.focus({{ window = "address:{addr}" }})')
            time.sleep(0.4)
            return addr
        time.sleep(0.1)
    raise SystemExit("test window did not appear")


def require_focus() -> None:
    if active_class() != TEST_CLASS:
        raise SystemExit(f"ABORT: focused window is {active_class()!r}, not the test window")


def close_window(addr: str) -> None:
    hypr("dispatch", f'hl.dsp.window.close({{ window = "address:{addr}" }})')


def test_auth() -> None:
    check("GET / without token is 401", http_get("/") == 401)
    check("GET /app.js without token is 401", http_get("/app.js") == 401)
    check("GET / with a wrong token is 401", http_get("/?t=" + "x" * len(TOKEN)) == 401)
    check("GET / with the token is 200", http_get(f"/?t={TOKEN}") == 200)
    check("GET /app.js with the cookie is 200", http_get("/app.js", {"Cookie": f"pcr={TOKEN}"}) == 200)
    check("wrong Host header is refused", http_get(f"/?t={TOKEN}", {"Host": "evil.example:8765"}) == 421)
    check("WebSocket without token is 401", Ws("").status == 401)
    check("WebSocket with a foreign Origin is 403", Ws(f"?t={TOKEN}", "http://evil.example").status == 403)


def test_pointer(ws: Ws) -> None:
    before = cursor()
    ws.send({"k": "m", "x": 40, "y": 25})
    time.sleep(0.15)
    moved = cursor()
    check(f"pointer moved {before} -> {moved}", moved != before)
    ws.send({"k": "m", "x": -40, "y": -25})
    time.sleep(0.15)


def test_typing(ws: Ws) -> None:
    out = SCRATCH / "typed.txt"
    addr = open_test_window(out)
    try:
        require_focus()
        ws.send({"k": "type", "bs": 0, "s": "ção é à"})
        ws.send({"k": "type", "bs": 0, "s": " abc"})
        ws.send({"k": "type", "bs": 1, "s": "d"})
        ws.send({"k": "key", "n": "enter"})
        time.sleep(0.8)
    finally:
        close_window(addr)
    time.sleep(0.3)
    typed = out.read_text() if out.exists() else ""
    check(f"typed text arrived: {typed!r}", typed == "ção é à abd\n")


def test_click(ws: Ws) -> None:
    addr = open_test_window(SCRATCH / "click.txt")
    try:
        win = next(c for c in clients() if c["address"] == addr)
        cx, cy = win["at"][0] + win["size"][0] // 2, win["at"][1] + win["size"][1] // 2
        start = cursor()
        ws.send({"k": "m", "x": cx - start[0], "y": cy - start[1]})
        time.sleep(0.2)
        require_focus()
        over = cursor()
        inside = win["at"][0] <= over[0] <= win["at"][0] + win["size"][0] and \
            win["at"][1] <= over[1] <= win["at"][1] + win["size"][1]
        if not inside:
            raise SystemExit("ABORT: pointer is not over the test window")
        ws.send({"k": "c", "b": "l"})
        ws.send({"k": "d", "b": "l", "on": True})
        ws.send({"k": "d", "b": "l", "on": False})
        time.sleep(0.2)
        check("click over the test window kept it focused", active_class() == TEST_CLASS)
        now = cursor()
        ws.send({"k": "m", "x": start[0] - now[0], "y": start[1] - now[1]})
    finally:
        close_window(addr)


def launch_and_close(ws: Ws, app: str, window_class: str) -> None:
    before = {c["address"] for c in clients() if c["class"] == window_class}
    ws.send({"k": "app", "n": app})
    new: set[str] = set()
    for _ in range(80):
        time.sleep(0.25)
        new = {c["address"] for c in clients() if c["class"] == window_class} - before
        if new:
            break
    check(f"{app} opened a new window", bool(new))
    time.sleep(1.0)
    for addr in new:
        close_window(addr)


def volume() -> str:
    return subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True).stdout.strip()


def test_volume(ws: Ws) -> None:
    before = volume()
    ws.send({"k": "key", "n": "volup"})
    time.sleep(0.6)
    raised = volume()
    ws.send({"k": "key", "n": "voldown"})
    time.sleep(0.6)
    check(f"volume key changed volume ({before} -> {raised} -> {volume()})", raised != before and volume() == before)


def test_rejects(ws: Ws) -> None:
    ws.send({"k": "app", "n": "rm -rf /"})
    ws.send({"k": "key", "n": "alt+f4"})
    ws.send({"k": "m", "x": 10 ** 9, "y": 0})
    ws.send({"k": "ping", "id": 7})
    check("unknown actions are ignored and the session survives", ws.recv() == {"k": "pong", "id": 7})


def default_sink() -> str:
    return subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout.strip()


def sink_names() -> str:
    return subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True).stdout


def test_phone_sound(ws: Ws) -> None:
    before = default_sink()
    offer = (ROOT / "scripts" / "offer.sdp").read_text()
    ws.send({"k": "audio", "on": True, "offer": offer})
    reply = ws.recv()
    answer = reply.get("answer", "")
    check("audio on answers with a WebRTC answer", reply.get("k") == "audio" and answer.startswith("v=0"))
    check("the answer carries Opus", "opus/48000/2" in answer.lower())
    check("the answer carries a candidate the phone can reach", "a=candidate" in answer)
    check("PC output moved to the phone sink", default_sink() == "pcr_phone")
    check("the publisher is running", publisher_running())
    ws.send({"k": "audio", "on": False})
    check("audio off is acknowledged", ws.recv() == {"k": "audio", "on": False})
    after = default_sink()
    check(f"audio off restores the previous output ({before} -> {after})", after == before)
    check("the phone sink is removed", "pcr_phone" not in sink_names())
    check("the publisher is stopped", not publisher_running())
    ws.send({"k": "audio", "on": True, "offer": "x" * 13000})
    ws.send({"k": "ping", "id": 9})
    check("an oversized offer is ignored", ws.recv() == {"k": "pong", "id": 9})


def test_restart_cleans_up(ws: Ws) -> None:
    before = default_sink()
    ws.send({"k": "audio", "on": True, "offer": (ROOT / "scripts" / "offer.sdp").read_text()})
    ws.recv()
    subprocess.run(["systemctl", "--user", "restart", "pc-remote"], check=True)
    time.sleep(3)
    check("a restart while streaming restores the output", default_sink() == before)
    check("a restart while streaming removes the phone sink", "pcr_phone" not in sink_names())
    check("a restart while streaming stops the publisher", not publisher_running())


def publisher_running() -> bool:
    time.sleep(0.5)
    out = subprocess.run(["pgrep", "-af", "rtsp://127.0.0.1:8554/pc"], capture_output=True, text=True).stdout
    return any("ffmpeg" in line.split(" ", 1)[1].split(" ")[0] for line in out.splitlines())


def test_super_keys() -> None:
    from pcremote.commands import Key, parse
    check("Super+t is the keys Super and T", parse('{"k":"super","n":"t"}') == Key((125, 20)))
    check("Super+Enter is the keys Super and Enter", parse('{"k":"super","n":"enter"}') == Key((125, 28)))
    check("Super+Right is the keys Super and Right", parse('{"k":"super","n":"right"}') == Key((125, 106)))
    check("Super with an unknown key is ignored", parse('{"k":"super","n":"F4"}') is None)
    check("the removed Ctrl shortcuts are ignored", parse('{"k":"key","n":"ctrl+c"}') is None)


def main() -> None:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    test_super_keys()
    if "--sound" in sys.argv:
        ws = Ws(f"?t={TOKEN}")
        test_phone_sound(ws)
        test_restart_cleans_up(Ws(f"?t={TOKEN}"))
        ws.close()
        failed = [name for name, ok in results if not ok]
        print(f"\n{len(results) - len(failed)}/{len(results)} passed")
        sys.exit(1 if failed else 0)
    test_auth()
    ws = Ws(f"?t={TOKEN}")
    check("WebSocket with token and own Origin is 101", ws.status == 101)
    ws.send({"k": "ping", "id": 1})
    check("ping gets a pong", ws.recv() == {"k": "pong", "id": 1})
    test_rejects(ws)
    test_pointer(ws)
    test_typing(ws)
    test_click(ws)
    if "--apps" in sys.argv:
        launch_and_close(ws, "firefox", "firefox")
        launch_and_close(ws, "kitty", "kitty")
        test_volume(ws)
    ws.close()
    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
