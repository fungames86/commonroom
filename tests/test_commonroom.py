#!/usr/bin/env python3
"""Checks for Commonroom: chat, call setup, and opening a game."""

from __future__ import annotations

import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "commonroom.py"
PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleDisplayName</key><string>{name}</string>
<key>CFBundleName</key><string>{name}</string>
</dict></plist>
"""


def make_app(folder: Path, name: str) -> None:
    app = folder / f"{name}.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "Resources").mkdir()
    (app / "Info.plist").write_text(PLIST.format(name=name))


class Server:
    def __init__(self, apps: Path, data: Path, remote: bool = False) -> None:
        cmd = [
            sys.executable,
            str(SERVER),
            "--root",
            str(ROOT),
            "--data",
            str(data),
            "--port",
            "0",
            "--host",
            "127.0.0.1",
            "--apps",
            str(apps),
            "--dry-open",
        ]
        if remote:
            cmd.append("--loopback-is-remote")
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        self.lines: list[str] = []
        self.url = ""
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        if not self.ready.wait(20) or not self.url:
            self.stop()
            raise AssertionError("server did not start:\n" + "".join(self.lines))
        self.port = int(self.url.rsplit(":", 1)[1])
        self.data = data

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.append(line)
            if line.startswith("COMMONROOM_READY "):
                self.url = line.split(None, 1)[1].strip()
                self.ready.set()

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=4)

    def __enter__(self) -> "Server":
        return self

    def __exit__(self, *_) -> None:
        self.stop()


class WS:
    def __init__(self, port: int, cookie: str = "") -> None:
        raw = socket.create_connection(("127.0.0.1", port), timeout=5)
        context = ssl._create_unverified_context()
        self.sock = context.wrap_socket(raw, server_hostname="localhost")
        self.sock.settimeout(5)
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        extra = f"Cookie: {cookie}\r\n" if cookie else ""
        self.sock.sendall(
            (
                "GET /ws HTTP/1.1\r\n"
                "Host: localhost\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                f"{extra}\r\n"
            ).encode()
        )
        data = b""
        while b"\r\n\r\n" not in data:
            data += self.sock.recv(4096)
        status = data.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            raise AssertionError(status.decode())

    def send(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(body))
        frame = bytearray([0x81])
        size = len(body)
        if size < 126:
            frame.append(0x80 | size)
        else:
            frame.append(0x80 | 126)
            frame += struct.pack("!H", size)
        frame += mask + masked
        self.sock.sendall(frame)

    def recv(self) -> dict:
        def exact(count: int) -> bytes:
            buf = b""
            while len(buf) < count:
                chunk = self.sock.recv(count - len(buf))
                if not chunk:
                    raise AssertionError("socket closed")
                buf += chunk
            return buf

        while True:
            header = exact(2)
            opcode = header[0] & 0x0F
            length = header[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", exact(8))[0]
            payload = exact(length) if length else b""
            if opcode == 9:
                continue
            if opcode == 8:
                raise AssertionError("server closed")
            if opcode == 1:
                return json.loads(payload.decode())

    def until(self, kind: str, tries: int = 12) -> dict:
        last = None
        for _ in range(tries):
            last = self.recv()
            if last.get("type") == kind:
                return last
        raise AssertionError(f"wanted {kind}, last was {last}")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url: str, cookie: str = "") -> tuple[int, bytes, dict]:
    context = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=context),
        NoRedirect(),
    )
    request = urllib.request.Request(url)
    if cookie:
        request.add_header("Cookie", cookie)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read(), dict(error.headers)


def header(headers: dict, name: str) -> str:
    want = name.lower()
    for key, value in headers.items():
        if key.lower() == want:
            return value
    return ""


def hello(ws: WS, name: str, user: str) -> dict:
    ws.send({"type": "hello", "name": name, "userId": user})
    return ws.until("welcome")


def test_pages() -> None:
    js = (ROOT / "web" / "app.js").read_text()
    html = (ROOT / "web" / "index.html").read_text()
    if "innerHTML" in js:
        raise AssertionError("app.js should build the page with text, not innerHTML")
    if "stun:" in js:
        raise AssertionError("calls should stay on the Wi-Fi")
    if 'id="code-input"' in html or "commonroom-code" in js:
        raise AssertionError("the typeable code should be gone")
    for needed in ("Come in", "Join with voice", "Join with video", "id=\"library\"", "id=\"log\""):
        if needed not in html:
            raise AssertionError(f"page is missing {needed}")


def test_room(server: Server) -> None:
    status, info, _headers = fetch(server.url + "/api/info")
    if status != 200:
        raise AssertionError(info)
    payload = json.loads(info)
    state = json.loads((server.data / "state.json").read_text())
    invite = state["invite"]
    if not payload["local"] or "code" in payload or payload.get("url") != payload.get("inviteUrl"):
        raise AssertionError(payload)
    if not payload["url"].endswith("/join/" + invite):
        raise AssertionError(payload)
    status, page, _headers = fetch(server.url + "/")
    if status != 200 or b"Come in" not in page:
        raise AssertionError("home page missing")
    status, blocked, _headers = fetch(server.url + "/../server/commonroom.py")
    if status != 404:
        raise AssertionError("path escape was served")
    status, style, _headers = fetch(server.url + "/style.css")
    if status != 200 or b"--amber" not in style:
        raise AssertionError("css missing")

    eli = WS(server.port)
    sam = WS(server.port)
    try:
        welcome = hello(eli, "Eli", "user-eli-1111")
        if "code" in welcome:
            raise AssertionError("welcome leaked the old code")
        names = [game["name"] for game in welcome["games"]]
        if names != ["Fake Town", "Epic Games Launcher"]:
            raise AssertionError(names)
        if any("path" in game for game in welcome["games"]):
            raise AssertionError("game path leaked")
        groups = {game["name"]: game["group"] for game in welcome["games"]}
        if groups["Epic Games Launcher"] != "launchers" or groups["Fake Town"] != "yours":
            raise AssertionError(groups)
        game_id = next(game["id"] for game in welcome["games"] if game["name"] == "Fake Town")
        hello(sam, "Sam", "user-sam-2222")
        eli.send({"type": "message", "channel": "general", "text": "hi from eli <b>safe</b>"})
        seen = eli.until("chat")
        if seen["text"] != "hi from eli <b>safe</b>" or seen["name"] != "Eli":
            raise AssertionError(seen)
        echoed = sam.until("chat")
        if echoed["text"] != seen["text"]:
            raise AssertionError(echoed)
        sam.send({"type": "message", "channel": "general", "text": "hi eli"})
        reply = eli.until("chat")
        if reply["name"] != "Sam":
            raise AssertionError(reply)
        echo = sam.until("chat")
        if echo["text"] != "hi eli":
            raise AssertionError(echo)

        mia = WS(server.port)
        try:
            back = hello(mia, "Mia", "user-mia-3333")
            texts = [item["text"] for item in back["messages"]["general"]]
            if "hi from eli <b>safe</b>" not in texts:
                raise AssertionError(texts)
        finally:
            mia.close()

        eli.send({"type": "new_channel", "name": "Builds"})
        channels = eli.until("channels")["channels"]
        if not any(item["id"] == "builds" for item in channels):
            raise AssertionError(channels)

        eli.send({"type": "open_dm", "userId": "user-sam-2222"})
        dm = eli.until("dm")
        eli.send({"type": "message", "channel": "dm:user-sam-2222", "text": "secret hello"})
        private = sam.until("chat")
        if private["channel"] != "dm:user-eli-1111" or private["text"] != "secret hello":
            raise AssertionError(private)

        sam.send({"type": "voice_join", "room": "hangout", "video": False})
        peers = sam.until("voice_peers")
        if peers["peers"]:
            raise AssertionError(peers)
        eli.send({"type": "voice_join", "room": "hangout", "video": True})
        eli_peers = eli.until("voice_peers")
        if [item["id"] for item in eli_peers["peers"]] != ["user-sam-2222"]:
            raise AssertionError(eli_peers)
        joined = sam.until("peer_joined")
        if joined["peer"]["id"] != "user-eli-1111":
            raise AssertionError(joined)
        eli.send({
            "type": "signal",
            "to": "user-sam-2222",
            "data": {"kind": "description", "description": {"type": "offer", "sdp": "v=0"}},
        })
        signal = sam.until("signal")
        if signal["from"] != "user-eli-1111" or signal["data"]["description"]["sdp"] != "v=0":
            raise AssertionError(signal)
        eli.send({
            "type": "signal",
            "to": "user-mia-3333",
            "data": {"kind": "description", "description": {"type": "offer", "sdp": "nope"}},
        })
        eli.send({"type": "voice_flags", "muted": True, "video": False})
        # Mia is gone. Sam should not receive a signal meant for Mia.
        sam.send({"type": "voice_leave"})
        eli.send({"type": "ring", "to": "user-sam-2222", "video": True})
        ringing = eli.until("ringing")
        if ringing["name"] != "Sam" or not ringing["video"]:
            raise AssertionError(ringing)
        incoming = sam.until("ring")
        if incoming["name"] != "Eli" or incoming["room"] != ringing["room"]:
            raise AssertionError(incoming)
        sam.send({"type": "ring_answer", "accept": False})
        result = eli.until("ring_result")
        if result["accept"]:
            raise AssertionError(result)

        eli.send({"type": "invite_game", "gameId": game_id})
        invite = sam.until("chat")
        if invite["kind"] != "play" or invite["gameName"] != "Fake Town":
            raise AssertionError(invite)
        eli.send({"type": "launch", "gameId": game_id})
        launched = eli.until("launched")
        if launched["name"] != "Fake Town":
            raise AssertionError(launched)
        opened = (server.data / "opened.log").read_text().strip().splitlines()
        if len(opened) != 1 or not opened[0].endswith("Fake Town.app"):
            raise AssertionError(opened)
        eli.send({"type": "launch", "gameId": "../not-a-game"})
        denied = eli.until("toast")
        if "not on this Mac" not in denied["text"]:
            raise AssertionError(denied)
        if len((server.data / "opened.log").read_text().strip().splitlines()) != 1:
            raise AssertionError("bad id opened a game")
    finally:
        eli.close()
        sam.close()


def test_invite(server: Server) -> None:
    status, page, _headers = fetch(server.url + "/")
    if status != 200 or b"invite link" not in page.lower() or b"Come in" in page:
        raise AssertionError((status, page[:180]))
    for path in ("/api/info", "/app.js", "/style.css", "/icon/aaaaaaaaaaaaaaaa.png"):
        status, _body, _headers = fetch(server.url + path)
        if status != 403:
            raise AssertionError((path, status))
    try:
        WS(server.port)
        raise AssertionError("websocket opened without an invite")
    except AssertionError as err:
        if "101" in str(err):
            raise
    invite = json.loads((server.data / "state.json").read_text())["invite"]
    status, wrong_page, _headers = fetch(server.url + "/join/not-the-invite")
    if status != 200 or b"invite link" not in wrong_page.lower():
        raise AssertionError((status, wrong_page[:180]))
    same_length = "a" * len(invite)
    if same_length == invite:
        same_length = "b" * len(invite)
    status, _body, _headers = fetch(server.url + "/join/" + same_length)
    if status != 200 or b"invite link" not in _body.lower():
        raise AssertionError("a guessed token was accepted")
    encoded = f"%{ord(invite[0]):02X}{invite[1:]}"
    status, _body, headers = fetch(server.url + "/join/" + encoded)
    if status != 302 or header(headers, "Location") != "/":
        raise AssertionError((status, headers))
    cookie = header(headers, "Set-Cookie")
    if f"commonroom_invite={invite}" not in cookie or "HttpOnly" not in cookie:
        raise AssertionError(cookie)
    sent = f"commonroom_invite={invite}"
    status, home, _headers = fetch(server.url + "/", cookie=sent)
    if status != 200 or b"Come in" not in home:
        raise AssertionError("invite cookie did not open the room")
    status, raw, _headers = fetch(server.url + "/api/info", cookie=sent)
    info = json.loads(raw)
    if status != 200 or info.get("local") or invite in json.dumps(info) or "code" in info:
        raise AssertionError(info)
    guest = WS(server.port, cookie=sent)
    try:
        welcome = hello(guest, "Guest", "user-guest-44")
        if welcome["you"]["local"] or "code" in welcome:
            raise AssertionError("a link guest must not open games directly")
        game_id = next(game["id"] for game in welcome["games"] if game["name"] == "Fake Town")
        guest.send({"type": "launch", "gameId": game_id})
        note = guest.until("toast")
        if "not in the room" not in note["text"]:
            raise AssertionError(note)
        if (server.data / "opened.log").exists():
            raise AssertionError("guest opened a game")
    finally:
        guest.close()


def test_persistence() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        apps = folder / "apps"
        apps.mkdir()
        make_app(apps, "Fake Town")
        data = folder / "data"
        first = Server(apps, data)
        try:
            ws = WS(first.port)
            hello(ws, "Eli", "user-eli-1111")
            ws.send({"type": "message", "channel": "ideas", "text": "build a boat"})
            ws.until("chat")
            ws.close()
        finally:
            first.stop()
        time.sleep(0.3)
        second = Server(apps, data)
        try:
            ws = WS(second.port)
            welcome = hello(ws, "Eli", "user-eli-1111")
            texts = [item["text"] for item in welcome["messages"]["ideas"]]
            if "build a boat" not in texts:
                raise AssertionError(texts)
            ws.close()
        finally:
            second.stop()


def main() -> None:
    test_pages()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        apps = folder / "apps"
        apps.mkdir()
        make_app(apps, "Fake Town")
        make_app(apps, "Audacity")
        make_app(apps, "Epic Games Launcher")
        with Server(apps, folder / "data") as server:
            test_room(server)
        with Server(apps, folder / "remote", remote=True) as server:
            test_invite(server)
    test_persistence()
    print("Commonroom checks passed")


if __name__ == "__main__":
    main()
