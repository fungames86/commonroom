#!/usr/bin/env python3
"""Commonroom: chat, call setup, and game opening on this Mac.

Messages stay in a file on this computer. A call is set up here, then the
sound and video go from one computer to the other on the same Wi-Fi.
Games open only from a click on this Mac.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 200_000
SKIP_APPS = {
    "audacity",
    "blender",
    "blockbench",
    "godot",
    "krita",
    "mcreator",
    "visual studio code",
    "gmodpatchtool",
    "contact map",
    "evie",
    "commonroom",
}
LAUNCHERS = {
    "epic games launcher",
    "geforcenow",
    "geforce now",
    "steam",
}
BANNED_ROOTS = (
    Path("/System"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/Library"),
)


def log(text: str) -> None:
    print(f"LOG {text}", flush=True)


def clean_name(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = "".join(ch for ch in text if ch.isprintable())
    text = text[:20].strip()
    return text or "Friend"


def clean_text(value: object) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch == "\n" or ch.isprintable())
    return text.strip()[:1000]


def clean_id(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", value):
        return value
    return None


def clean_channel_name(value: object) -> str | None:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^a-z0-9 -]", "", text)
    text = re.sub(r"\s+", "-", text).strip("-")[:18]
    if not text or text in {"hangout", "general"}:
        return None
    return text


def clean_room(value: object) -> str | None:
    if value == "hangout":
        return "hangout"
    if isinstance(value, str) and re.fullmatch(r"call-[a-f0-9]{6}", value):
        return value
    return None


def lan_ip() -> str:
    for iface in ("en0", "en1"):
        try:
            done = subprocess.run(
                ["ipconfig", "getifaddr", iface],
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        ip = done.stdout.strip()
        if done.returncode == 0 and ip:
            return ip
    return "127.0.0.1"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def port_open(port: int) -> bool:
    sock = socket.socket()
    sock.settimeout(0.4)
    try:
        sock.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def ensure_cert(data: Path, ips: list[str]) -> tuple[Path, Path]:
    cert = data / "cert.pem"
    key = data / "key.pem"
    stamp = data / "cert.san"
    names = ["DNS:localhost", "DNS:commonroom.local"]
    for ip in dict.fromkeys(["127.0.0.1", *ips]):
        names.append(f"IP:{ip}")
    wanted = ",".join(names)
    if cert.exists() and key.exists() and stamp.exists() and stamp.read_text() == wanted:
        return cert, key
    cnf = data / "cert.cnf"
    cnf.write_text(
        "\n".join(
            [
                "[req]",
                "distinguished_name = dn",
                "x509_extensions = v3",
                "prompt = no",
                "[dn]",
                "CN = Commonroom",
                "[v3]",
                f"subjectAltName = {wanted}",
                "keyUsage = digitalSignature, keyEncipherment",
                "extendedKeyUsage = serverAuth",
                "basicConstraints = CA:FALSE",
                "",
            ]
        )
    )
    done = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "825",
            "-nodes",
            "-config",
            str(cnf),
        ],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0 or not cert.exists():
        raise SystemExit(done.stderr.strip() or "Could not make the local certificate.")
    stamp.write_text(wanted)
    return cert, key


def load_plist_value(plist: Path, key: str) -> str:
    try:
        done = subprocess.run(
            ["plutil", "-extract", key, "raw", "-o", "-", str(plist)],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if done.returncode != 0:
        return ""
    return done.stdout.strip()


def app_is_safe(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in BANNED_ROOTS:
        try:
            resolved.relative_to(root)
            return False
        except ValueError:
            continue
    return True


def find_icon_file(app: Path) -> Path | None:
    resources = app / "Contents" / "Resources"
    plist = app / "Contents" / "Info.plist"
    names = []
    if plist.exists():
        icon = load_plist_value(plist, "CFBundleIconFile")
        if icon:
            names.append(icon)
            if not icon.endswith(".icns"):
                names.append(icon + ".icns")
    names.extend(["AppIcon.icns", "icon.icns", "shortcut.icns"])
    for name in names:
        candidate = resources / name
        if candidate.is_file():
            return candidate
    if resources.is_dir():
        found = sorted(resources.glob("*.icns"))
        if found:
            return found[0]
    return None


def render_icon(app: Path, dest: Path) -> bool:
    source = find_icon_file(app)
    if source is None:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    stamp = dest.with_suffix(".stamp")
    mark = f"{source}:{source.stat().st_mtime_ns}"
    if dest.exists() and stamp.exists() and stamp.read_text() == mark:
        return True
    done = subprocess.run(
        ["sips", "-s", "format", "png", str(source), "--out", str(dest)],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0 or not dest.exists():
        return False
    stamp.write_text(mark)
    return True


def frame_bytes(opcode: int, payload: bytes) -> bytes:
    out = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        out.append(size)
    elif size < 65536:
        out.append(126)
        out += struct.pack("!H", size)
    else:
        out.append(127)
        out += struct.pack("!Q", size)
    out += payload
    return bytes(out)


async def ws_send(writer: asyncio.StreamWriter, text: str) -> None:
    writer.write(frame_bytes(1, text.encode()))
    await writer.drain()


async def read_exact(reader: asyncio.StreamReader, size: int) -> bytes | None:
    if size == 0:
        return b""
    try:
        return await reader.readexactly(size)
    except asyncio.IncompleteReadError:
        return None


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bool, bytes] | None:
    header = await read_exact(reader, 2)
    if header is None:
        return None
    fin = bool(header[0] & 0x80)
    opcode = header[0] & 0x0F
    masked = bool(header[1] & 0x80)
    length = header[1] & 0x7F
    if length == 126:
        raw = await read_exact(reader, 2)
        if raw is None:
            return None
        length = struct.unpack("!H", raw)[0]
    elif length == 127:
        raw = await read_exact(reader, 8)
        if raw is None:
            return None
        length = struct.unpack("!Q", raw)[0]
    if length > MAX_FRAME:
        return None
    mask = b""
    if masked:
        got = await read_exact(reader, 4)
        if got is None:
            return None
        mask = got
    payload = await read_exact(reader, length)
    if payload is None:
        return None
    if mask:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return opcode, fin, payload


async def read_http_head(reader: asyncio.StreamReader) -> dict | None:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = await reader.read(1024)
        if not chunk:
            return None
        data += chunk
        if len(data) > 65536:
            return None
    head = data.split(b"\r\n\r\n", 1)[0].decode("latin1", "replace")
    lines = head.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2:
        return None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    target = parts[1]
    path = target.split("?", 1)[0]
    return {"method": parts[0], "path": path, "headers": headers}


def accept_key(key: str) -> str:
    digest = hashlib.sha1((key + GUID).encode()).digest()
    return base64.b64encode(digest).decode()


class Client:
    def __init__(self, writer: asyncio.StreamWriter, local: bool) -> None:
        self.writer = writer
        self.local = local
        self.user_id = ""
        self.name = ""
        self.conn_id = ""
        self.voice_room = ""
        self.muted = False
        self.video = False
        self.activity = ""
        self.dead = False
        self.dropped = False
        self.hits: list[float] = []
        self.last_slow = 0.0
        self.type_hits: list[float] = []
        self.ring_from = ""
        self.ring_to = ""
        self.ring_room = ""
        self.ring_video = False


class Hub:
    def __init__(self, data: Path, roots: list[Path], extras: list[Path], dry_open: bool) -> None:
        self.data = data
        self.roots = roots
        self.extras = extras
        self.dry_open = dry_open
        self.path = data / "state.json"
        self.icon_dir = data / "icons"
        self.store = self.load_store()
        self.clients: dict[str, Client] = {}
        self.by_user: dict[str, Client] = {}
        self.voice: dict[str, set[str]] = {}
        self.call_members: dict[str, set[str]] = {}
        self.open_requests: dict[str, dict] = {}
        self.games: list[dict] = []
        self.games_by_id: dict[str, dict] = {}
        self.host = "0.0.0.0"
        self.port = 8734
        self.loopback_is_remote = False

    def load_store(self) -> dict:
        if self.path.exists():
            try:
                store = json.loads(self.path.read_text())
            except (OSError, json.JSONDecodeError):
                store = {}
        else:
            store = {}
        invite = str(store.get("invite") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,80}", invite):
            store["invite"] = secrets.token_urlsafe(18)
        store.setdefault(
            "channels",
            [
                {"id": "general", "name": "general", "kind": "text"},
                {"id": "games", "name": "games", "kind": "text"},
                {"id": "ideas", "name": "ideas", "kind": "text"},
                {"id": "hangout", "name": "Hangout", "kind": "voice"},
            ],
        )
        messages = store.setdefault("messages", {})
        messages.setdefault(
            "general",
            [
                {
                    "id": "welcome",
                    "userId": "commonroom",
                    "name": "Commonroom",
                    "text": "This room is yours. Say hello, start a call, or open a game.",
                    "ts": int(time.time() * 1000),
                    "kind": "system",
                }
            ],
        )
        for channel in store["channels"]:
            if channel["kind"] == "text":
                messages.setdefault(channel["id"], [])
        store.setdefault("dms", {})
        store.setdefault("names", {"commonroom": "Commonroom"})
        return store

    def save(self) -> None:
        blob = json.dumps(self.store, indent=2).encode()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(blob)
        tmp.replace(self.path)

    def scan_games(self) -> None:
        found: list[dict] = []
        seen: set[str] = set()
        for root in self.roots:
            if not root.is_dir():
                continue
            for app in sorted(root.glob("*.app")):
                self.add_game(found, seen, app, "yours")
        for app in self.extras:
            self.add_game(found, seen, app, "launchers")
        rank = {"yours": 0, "launchers": 1}
        found.sort(key=lambda game: (rank.get(game["group"], 2), game["name"].lower()))
        self.games = found
        self.games_by_id = {game["id"]: game for game in found}

    def add_game(self, found: list[dict], seen: set[str], app: Path, group: str) -> None:
        if not app.is_dir() or not app_is_safe(app):
            return
        folder = app.stem
        plist = app / "Contents" / "Info.plist"
        display = ""
        if plist.exists():
            display = load_plist_value(plist, "CFBundleDisplayName") or load_plist_value(
                plist, "CFBundleName"
            )
        name = display or folder
        key = name.lower()
        folder_key = folder.lower()
        if key in SKIP_APPS or folder_key in SKIP_APPS:
            return
        if key in LAUNCHERS or folder_key in LAUNCHERS:
            group = "launchers"
        real = str(app)
        if real in seen:
            return
        seen.add(real)
        game_id = hashlib.sha256(real.encode()).hexdigest()[:16]
        found.append({"id": game_id, "name": name, "group": group, "path": real})

    def public_games(self) -> list[dict]:
        return [
            {"id": game["id"], "name": game["name"], "group": game["group"]}
            for game in self.games
        ]

    def member_view(self, client: Client) -> dict:
        return {
            "id": client.user_id,
            "name": client.name,
            "activity": client.activity,
            "voice": client.voice_room,
            "muted": client.muted,
            "video": client.video,
        }

    def members(self) -> list[dict]:
        return [self.member_view(client) for client in self.by_user.values()]

    async def send(self, client: Client, payload: dict) -> None:
        if client.dead or client.dropped:
            return
        try:
            await ws_send(client.writer, json.dumps(payload, separators=(",", ":")))
        except (ConnectionError, OSError, RuntimeError):
            client.dead = True

    async def broadcast(self, payload: dict, skip: str = "") -> None:
        for client in list(self.by_user.values()):
            if skip and client.user_id == skip:
                continue
            await self.send(client, payload)

    async def broadcast_presence(self) -> None:
        await self.broadcast({"type": "presence", "members": self.members()})

    def allow(self, client: Client, bucket: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        hits = client.hits if bucket == "msg" else client.type_hits
        kept = [stamp for stamp in hits if now - stamp < window]
        if len(kept) >= limit:
            if bucket == "msg":
                client.hits = kept
            else:
                client.type_hits = kept
            return False
        kept.append(now)
        if bucket == "msg":
            client.hits = kept
        else:
            client.type_hits = kept
        return True

    async def slow(self, client: Client) -> None:
        now = time.monotonic()
        if now - client.last_slow > 3:
            client.last_slow = now
            await self.send(client, {"type": "toast", "text": "Slow down a little."})

    def push_message(self, bucket: list, message: dict) -> dict:
        bucket.append(message)
        if len(bucket) > 300:
            del bucket[:-300]
        self.save()
        return message

    def make_message(self, client: Client, text: str, kind: str = "chat", **extra: object) -> dict:
        message = {
            "id": secrets.token_hex(8),
            "userId": client.user_id,
            "name": client.name,
            "text": text,
            "ts": int(time.time() * 1000),
            "kind": kind,
        }
        message.update(extra)
        return message

    def history(self, channel_id: str) -> list:
        return list(self.store["messages"].get(channel_id, []))[-80:]

    def dm_key(self, left: str, right: str) -> str:
        return "|".join(sorted((left, right)))

    def dm_list(self, user_id: str) -> list[dict]:
        found = []
        for key, messages in self.store["dms"].items():
            ids = key.split("|")
            if user_id not in ids or len(ids) != 2 or not messages:
                continue
            other = ids[0] if ids[1] == user_id else ids[1]
            last = messages[-1]
            found.append(
                {
                    "userId": other,
                    "name": self.store["names"].get(other, "Friend"),
                    "channel": f"dm:{other}",
                    "unread": last.get("userId") != user_id,
                }
            )
        return found

    def text_channels(self) -> list[dict]:
        return [dict(channel) for channel in self.store["channels"]]

    async def welcome(self, client: Client) -> None:
        await self.send(
            client,
            {
                "type": "welcome",
                "you": {"id": client.user_id, "name": client.name, "local": client.local},
                "channels": self.text_channels(),
                "messages": {
                    channel["id"]: self.history(channel["id"])
                    for channel in self.store["channels"]
                    if channel["kind"] == "text"
                },
                "dms": self.dm_list(client.user_id),
                "members": self.members(),
                "games": self.public_games(),
            },
        )

    async def register(self, client: Client, hello: dict) -> None:
        user_id = clean_id(hello.get("userId")) or ("u" + secrets.token_hex(6))
        old = self.by_user.get(user_id)
        if old is not None:
            await self.send(old, {"type": "replaced"})
            await self.drop(old)
        client.user_id = user_id
        client.name = clean_name(hello.get("name"))
        client.conn_id = secrets.token_hex(4)
        self.clients[client.conn_id] = client
        self.by_user[user_id] = client
        self.store["names"][user_id] = client.name
        self.save()
        await self.welcome(client)
        await self.broadcast_presence()

    async def drop(self, client: Client) -> None:
        if client.dropped:
            return
        client.dropped = True
        await self.voice_leave(client, presence=False)
        await self.cancel_ring(client, quiet=True)
        self.clients.pop(client.conn_id, None)
        if self.by_user.get(client.user_id) is client:
            self.by_user.pop(client.user_id, None)
        if client.user_id:
            await self.broadcast_presence()
        try:
            client.writer.close()
        except OSError:
            pass

    async def session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, local: bool) -> None:
        treated_local = local and not self.loopback_is_remote
        client = Client(writer, treated_local)
        try:
            first = await self.read_text(reader, writer)
            if first is None:
                return
            try:
                hello = json.loads(first)
            except json.JSONDecodeError:
                return
            if hello.get("type") != "hello":
                return
            await self.register(client, hello)
            while not client.dropped:
                raw = await self.read_text(reader, writer)
                if raw is None or client.dropped:
                    break
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict):
                    await self.handle(client, message)
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            await self.drop(client)

    async def read_text(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> str | None:
        chunks: list[bytes] = []
        while True:
            frame = await read_frame(reader)
            if frame is None:
                return None
            opcode, fin, payload = frame
            if opcode == 8:
                return None
            if opcode == 9:
                try:
                    writer.write(frame_bytes(10, payload))
                    await writer.drain()
                except (ConnectionError, OSError):
                    return None
                continue
            if opcode == 10:
                continue
            if opcode in (1, 0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")
                continue
            return None

    async def handle(self, client: Client, message: dict) -> None:
        kind = message.get("type")
        if kind == "message":
            await self.on_message(client, message)
        elif kind == "typing":
            await self.on_typing(client, message)
        elif kind == "new_channel":
            await self.on_new_channel(client, message)
        elif kind == "open_dm":
            await self.on_open_dm(client, message)
        elif kind == "voice_join":
            await self.voice_join(client, message)
        elif kind == "voice_leave":
            await self.voice_leave(client)
        elif kind == "voice_flags":
            await self.voice_flags(client, message)
        elif kind == "signal":
            await self.relay_signal(client, message)
        elif kind == "ring":
            await self.ring(client, message)
        elif kind == "ring_answer":
            await self.ring_answer(client, message)
        elif kind == "ring_cancel":
            await self.cancel_ring(client, quiet=False)
        elif kind == "launch":
            await self.launch(client, str(message.get("gameId") or ""), invited=False)
        elif kind == "invite_game":
            await self.invite_game(client, str(message.get("gameId") or ""))
        elif kind == "ask_open":
            await self.ask_open(client, str(message.get("gameId") or ""))
        elif kind == "open_decline":
            await self.open_decline(client, str(message.get("requestId") or ""))
        elif kind == "activity":
            await self.set_activity(client, clean_text(message.get("text"))[:40])
        elif kind == "games":
            self.scan_games()
            await self.send(client, {"type": "games", "games": self.public_games()})

    async def on_message(self, client: Client, message: dict) -> None:
        if not self.allow(client, "msg", 8, 4):
            await self.slow(client)
            return
        text = clean_text(message.get("text"))
        if not text:
            return
        channel = str(message.get("channel") or "")
        if channel.startswith("dm:"):
            await self.on_dm(client, channel[3:], text)
            return
        known = {item["id"] for item in self.store["channels"] if item["kind"] == "text"}
        if channel not in known:
            return
        item = self.make_message(client, text)
        self.push_message(self.store["messages"].setdefault(channel, []), item)
        await self.broadcast({"type": "chat", "channel": channel, **item})

    async def on_dm(self, client: Client, other: str, text: str) -> None:
        other_id = clean_id(other)
        if not other_id or other_id == client.user_id:
            return
        if other_id not in self.by_user and other_id not in self.store["names"]:
            await self.send(client, {"type": "toast", "text": "Pick someone who is here."})
            return
        item = self.make_message(client, text)
        key = self.dm_key(client.user_id, other_id)
        self.push_message(self.store["dms"].setdefault(key, []), item)
        await self.send(client, {"type": "chat", "channel": f"dm:{other_id}", **item})
        target = self.by_user.get(other_id)
        if target is not None:
            await self.send(target, {"type": "chat", "channel": f"dm:{client.user_id}", **item})

    async def on_open_dm(self, client: Client, message: dict) -> None:
        other = clean_id(message.get("userId"))
        if not other or other == client.user_id:
            return
        key = self.dm_key(client.user_id, other)
        await self.send(
            client,
            {
                "type": "dm",
                "channel": f"dm:{other}",
                "name": self.store["names"].get(other, "Friend"),
                "userId": other,
                "messages": list(self.store["dms"].get(key, []))[-80:],
            },
        )

    async def on_typing(self, client: Client, message: dict) -> None:
        if not self.allow(client, "type", 1, 1.5):
            return
        channel = str(message.get("channel") or "")
        await self.broadcast(
            {"type": "typing", "channel": channel, "id": client.user_id, "name": client.name},
            skip=client.user_id,
        )

    async def on_new_channel(self, client: Client, message: dict) -> None:
        name = clean_channel_name(message.get("name"))
        if not name:
            await self.send(client, {"type": "toast", "text": "Use letters and numbers for the room name."})
            return
        text_rooms = [item for item in self.store["channels"] if item["kind"] == "text"]
        if len(text_rooms) >= 12:
            await self.send(client, {"type": "toast", "text": "You already have a lot of rooms."})
            return
        if any(item["id"] == name for item in self.store["channels"]):
            await self.send(client, {"type": "toast", "text": "That room is already here."})
            return
        self.store["channels"].append({"id": name, "name": name, "kind": "text"})
        self.store["messages"].setdefault(name, [])
        self.save()
        await self.broadcast({"type": "channels", "channels": self.text_channels()})

    async def voice_join(self, client: Client, message: dict) -> None:
        room = clean_room(message.get("room"))
        if room is None:
            return
        if room.startswith("call-") and client.user_id not in self.call_members.get(room, set()):
            await self.send(client, {"type": "toast", "text": "That call is not yours."})
            return
        if client.voice_room and client.voice_room != room:
            await self.voice_leave(client, presence=False)
        client.voice_room = room
        client.video = bool(message.get("video"))
        client.muted = False
        people = self.voice.setdefault(room, set())
        others = [pid for pid in people if pid != client.user_id]
        people.add(client.user_id)
        peers = []
        for pid in others:
            other = self.by_user.get(pid)
            if other is not None:
                peers.append(self.member_view(other))
                await self.send(
                    other,
                    {"type": "peer_joined", "room": room, "peer": self.member_view(client)},
                )
        await self.send(client, {"type": "voice_peers", "room": room, "peers": peers})
        await self.broadcast_presence()

    async def voice_leave(self, client: Client, presence: bool = True) -> None:
        room = client.voice_room
        if not room:
            return
        client.voice_room = ""
        client.muted = False
        client.video = False
        people = self.voice.get(room, set())
        people.discard(client.user_id)
        if not people:
            self.voice.pop(room, None)
        for pid in list(people):
            other = self.by_user.get(pid)
            if other is not None:
                await self.send(other, {"type": "peer_left", "id": client.user_id, "room": room})
        if presence and not client.dropped:
            await self.broadcast_presence()

    async def voice_flags(self, client: Client, message: dict) -> None:
        if not client.voice_room:
            return
        client.muted = bool(message.get("muted"))
        client.video = bool(message.get("video"))
        await self.broadcast_presence()

    async def relay_signal(self, client: Client, message: dict) -> None:
        target = self.by_user.get(str(message.get("to") or ""))
        data = message.get("data")
        if target is None or not isinstance(data, dict):
            return
        if not client.voice_room or client.voice_room != target.voice_room:
            return
        kind = data.get("kind")
        if kind not in {"description", "ice"}:
            return
        raw = json.dumps(data)
        if len(raw) > 100_000:
            return
        await self.send(target, {"type": "signal", "from": client.user_id, "data": data})

    async def ring(self, client: Client, message: dict) -> None:
        target = self.by_user.get(str(message.get("to") or ""))
        if target is None or target.user_id == client.user_id:
            await self.send(client, {"type": "toast", "text": "That person is not here."})
            return
        if target.ring_from or client.ring_to:
            await self.send(client, {"type": "toast", "text": "Someone is already calling."})
            return
        room = "call-" + secrets.token_hex(3)
        video = bool(message.get("video"))
        self.call_members[room] = {client.user_id, target.user_id}
        client.ring_to = target.user_id
        client.ring_room = room
        client.ring_video = video
        target.ring_from = client.user_id
        target.ring_room = room
        target.ring_video = video
        await self.send(
            target,
            {
                "type": "ring",
                "from": client.user_id,
                "name": client.name,
                "video": video,
                "room": room,
            },
        )
        await self.send(
            client,
            {"type": "ringing", "to": target.user_id, "name": target.name, "video": video, "room": room},
        )

    async def ring_answer(self, client: Client, message: dict) -> None:
        caller = self.by_user.get(client.ring_from)
        room = client.ring_room
        video = client.ring_video
        accept = bool(message.get("accept"))
        client.ring_from = ""
        client.ring_room = ""
        if caller is not None:
            caller.ring_to = ""
            caller.ring_room = ""
            await self.send(
                caller,
                {
                    "type": "ring_result",
                    "accept": accept,
                    "room": room if accept else "",
                    "video": video,
                    "from": client.user_id,
                    "name": client.name,
                },
            )
        if not accept and room:
            self.call_members.pop(room, None)

    async def cancel_ring(self, client: Client, quiet: bool = False) -> None:
        del quiet
        other_id = client.ring_to or client.ring_from
        room = client.ring_room
        client.ring_to = ""
        client.ring_from = ""
        client.ring_room = ""
        if room:
            self.call_members.pop(room, None)
        other = self.by_user.get(other_id)
        if other is None:
            return
        if other.ring_from == client.user_id or other.ring_to == client.user_id:
            other.ring_from = ""
            other.ring_to = ""
            other.ring_room = ""
            await self.send(other, {"type": "ring_cancel", "from": client.user_id})

    def game(self, game_id: str) -> dict | None:
        return self.games_by_id.get(game_id)

    async def launch(self, client: Client, game_id: str, invited: bool) -> None:
        game = self.game(game_id)
        if game is None:
            await self.send(client, {"type": "toast", "text": "That game is not on this Mac."})
            return
        if not client.local:
            await self.ask_open(client, game_id)
            return
        path = game["path"]
        if self.dry_open:
            with (self.data / "opened.log").open("a") as handle:
                handle.write(path + "\n")
        else:
            try:
                subprocess.Popen(["open", path])
            except OSError:
                await self.send(client, {"type": "toast", "text": f"Could not open {game['name']}."})
                return
        client.activity = f"Playing {game['name']}"[:40]
        note = self.make_message(client, f"{client.name} opened {game['name']}.", kind="system")
        note["userId"] = "commonroom"
        note["name"] = "Commonroom"
        self.push_message(self.store["messages"].setdefault("games", []), note)
        await self.broadcast({"type": "chat", "channel": "games", **note})
        await self.broadcast_presence()
        await self.send(client, {"type": "launched", "gameId": game_id, "name": game["name"]})

    async def invite_game(self, client: Client, game_id: str) -> None:
        if not self.allow(client, "msg", 8, 4):
            await self.slow(client)
            return
        game = self.game(game_id)
        if game is None:
            return
        item = self.make_message(
            client,
            f"{client.name} wants to play {game['name']}.",
            kind="play",
            gameId=game["id"],
            gameName=game["name"],
        )
        self.push_message(self.store["messages"].setdefault("games", []), item)
        await self.broadcast({"type": "chat", "channel": "games", **item})

    async def ask_open(self, client: Client, game_id: str) -> None:
        game = self.game(game_id)
        if game is None:
            await self.send(client, {"type": "toast", "text": "That game is not on this Mac."})
            return
        locals_here = [person for person in self.by_user.values() if person.local]
        if client.local:
            await self.launch(client, game_id, invited=False)
            return
        if not locals_here:
            await self.send(
                client,
                {"type": "toast", "text": "The Mac that opens games is not in the room right now."},
            )
            return
        request_id = secrets.token_hex(4)
        self.open_requests[request_id] = {
            "gameId": game_id,
            "from": client.user_id,
            "name": client.name,
        }
        for person in locals_here:
            await self.send(
                person,
                {
                    "type": "open_request",
                    "requestId": request_id,
                    "from": client.user_id,
                    "name": client.name,
                    "gameId": game_id,
                    "gameName": game["name"],
                },
            )
        await self.send(client, {"type": "toast", "text": f"Asked this Mac to open {game['name']}."})

    async def open_decline(self, client: Client, request_id: str) -> None:
        if not client.local:
            return
        request = self.open_requests.pop(request_id, None)
        if not request:
            return
        asker = self.by_user.get(request["from"])
        if asker is not None:
            await self.send(asker, {"type": "toast", "text": "Not opening that right now."})

    async def set_activity(self, client: Client, text: str) -> None:
        client.activity = text
        await self.broadcast_presence()

    def invite_url(self) -> str:
        return f"https://{lan_ip()}:{self.port}/join/{self.store['invite']}"


def same_secret(left: str, right: str) -> bool:
    if not left or len(left) != len(right):
        return False
    return secrets.compare_digest(left, right)


def cookie_value(headers: dict, name: str) -> str:
    for part in headers.get("cookie", "").split(";"):
        piece = part.strip()
        prefix = name + "="
        if piece.startswith(prefix):
            return piece[len(prefix):]
    return ""


def host_here(hub: Hub, local: bool) -> bool:
    return local and not hub.loopback_is_remote


def invite_ok(hub: Hub, headers: dict) -> bool:
    return same_secret(cookie_value(headers, "commonroom_invite"), str(hub.store["invite"]))


def admitted(hub: Hub, local: bool, headers: dict) -> bool:
    return host_here(hub, local) or invite_ok(hub, headers)


LOCKED_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Commonroom</title>
<style>body{background:#14110e;color:#f6efe6;font-family:"Avenir Next",sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center;text-align:center;margin:0;padding:24px;}main{max-width:28rem;}p{line-height:1.4;}</style>
</head><body><main><h1>Commonroom</h1><p>You need an invite link to join.</p>
<p>Ask the person who opened Commonroom on their Mac to send you their link.</p></main></body></html>
"""


def static_file(web: Path, url_path: str) -> Path | None:
    if url_path == "/":
        relative = "index.html"
    else:
        relative = url_path.lstrip("/")
    if not relative or "\\" in relative or ".." in relative.split("/"):
        return None
    candidate = (web / relative).resolve()
    try:
        candidate.relative_to(web.resolve())
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


async def http_response(
    writer: asyncio.StreamWriter,
    status: str,
    body: bytes,
    content_type: str,
    extra: list[str] | None = None,
) -> None:
    lines = [
        f"HTTP/1.1 {status}",
        f"Content-Type: {content_type}",
        f"Content-Length: {len(body)}",
        "Cache-Control: no-store",
        "X-Content-Type-Options: nosniff",
        "Content-Security-Policy: default-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'",
    ]
    if extra:
        lines.extend(extra)
    lines.append("Connection: close")
    lines.append("")
    lines.append("")
    writer.write("\r\n".join(lines).encode() + body)
    await writer.drain()


async def locked_page(writer: asyncio.StreamWriter) -> None:
    await http_response(writer, "200 OK", LOCKED_PAGE.encode(), "text/html; charset=utf-8")


def is_local(writer: asyncio.StreamWriter) -> bool:
    peer = writer.get_extra_info("peername")
    if not peer:
        return False
    return peer[0] in {"127.0.0.1", "::1"}


async def serve_join(hub: Hub, writer: asyncio.StreamWriter, path: str) -> None:
    token = urllib.parse.unquote(path.removeprefix("/join/"))
    if "/" in token or not same_secret(token, str(hub.store["invite"])):
        await locked_page(writer)
        return
    cookie = (
        "commonroom_invite="
        + str(hub.store["invite"])
        + "; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=31536000"
    )
    await http_response(
        writer,
        "302 Found",
        b"Moved",
        "text/plain; charset=utf-8",
        extra=["Location: /", "Set-Cookie: " + cookie],
    )


async def serve_http(hub: Hub, web: Path, writer: asyncio.StreamWriter, head: dict, local: bool) -> None:
    path = head["path"]
    if path.startswith("/join/"):
        await serve_join(hub, writer, path)
        return
    if not admitted(hub, local, head["headers"]):
        if path == "/" or path.endswith(".html"):
            await locked_page(writer)
        else:
            await http_response(writer, "403 Forbidden", b"Invite required", "text/plain")
        return
    if path == "/api/info":
        payload = {
            "local": host_here(hub, local),
            "name": "Commonroom",
        }
        if host_here(hub, local):
            link = hub.invite_url()
            payload["url"] = link
            payload["inviteUrl"] = link
        await http_response(
            writer,
            "200 OK",
            json.dumps(payload).encode(),
            "application/json; charset=utf-8",
        )
        return
    if path.startswith("/icon/"):
        name = path.removeprefix("/icon/")
        if not re.fullmatch(r"[a-f0-9]{16}\.png", name):
            await http_response(writer, "404 Not Found", b"Not found", "text/plain")
            return
        game_id = name[:-4]
        game = hub.game(game_id)
        if game is None:
            await http_response(writer, "404 Not Found", b"Not found", "text/plain")
            return
        dest = hub.icon_dir / name
        ready = await asyncio.to_thread(render_icon, Path(game["path"]), dest)
        if not ready:
            await http_response(writer, "404 Not Found", b"Not found", "text/plain")
            return
        await http_response(writer, "200 OK", dest.read_bytes(), "image/png")
        return
    found = static_file(web, path)
    if found is None:
        await http_response(writer, "404 Not Found", b"Not found", "text/plain; charset=utf-8")
        return
    content_type = CONTENT_TYPES.get(found.suffix.lower(), "application/octet-stream")
    await http_response(writer, "200 OK", found.read_bytes(), content_type)


async def handle_connection(
    hub: Hub, web: Path, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        head = await read_http_head(reader)
        if head is None:
            return
        local = is_local(writer)
        upgrade = head["headers"].get("upgrade", "")
        if head["path"] == "/ws" and upgrade.lower() == "websocket":
            if not admitted(hub, local, head["headers"]):
                await http_response(writer, "403 Forbidden", b"Invite required", "text/plain")
                return
            key = head["headers"].get("sec-websocket-key", "")
            if not key:
                return
            accept = accept_key(key)
            writer.write(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode()
            )
            await writer.drain()
            await hub.session(reader, writer, local)
            return
        if head["method"] == "GET":
            await serve_http(hub, web, writer, head, local)
        else:
            await http_response(writer, "405 Method Not Allowed", b"No", "text/plain")
    except (ConnectionError, OSError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


def existing_server(data: Path) -> str | None:
    pid_path = data / "commonroom.pid.json"
    if not pid_path.exists():
        return None
    try:
        info = json.loads(pid_path.read_text())
        pid = int(info["pid"])
        port = int(info["port"])
        url = str(info["url"])
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None
    if pid_alive(pid) and port_open(port):
        return url
    return None


def write_pid(data: Path, port: int, url: str) -> None:
    blob = json.dumps({"pid": os.getpid(), "port": port, "url": url})
    (data / "commonroom.pid.json").write_text(blob)


def clear_pid(data: Path) -> None:
    pid_path = data / "commonroom.pid.json"
    try:
        info = json.loads(pid_path.read_text())
        if int(info.get("pid", -1)) == os.getpid():
            pid_path.unlink()
    except (OSError, ValueError, json.JSONDecodeError):
        pass


async def serve(hub: Hub, web: Path, cert: Path, key: Path) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)

    async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await handle_connection(hub, web, reader, writer)

    if hub.port == 0:
        server = await asyncio.start_server(connection, hub.host, 0, ssl=context)
        hub.port = server.sockets[0].getsockname()[1]
    else:
        server = None
        error: OSError | None = None
        for port in range(hub.port, hub.port + 10):
            try:
                server = await asyncio.start_server(connection, hub.host, port, ssl=context)
                hub.port = port
                break
            except OSError as exc:
                error = exc
        if server is None:
            raise SystemExit(f"Could not listen ({error})")

    url = f"https://127.0.0.1:{hub.port}"
    write_pid(hub.data, hub.port, url)
    print(f"COMMONROOM_READY {url}", flush=True)

    def shutdown() -> None:
        server.close()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, shutdown)
        except NotImplementedError:
            pass
    async with server:
        await server.serve_forever()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Commonroom local server")
    parser.add_argument("--root", required=True, help="Folder that contains web/")
    parser.add_argument("--data", required=True, help="Where chats and the invite link are saved")
    parser.add_argument("--port", type=int, default=8734)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--apps", action="append", default=[])
    parser.add_argument("--dry-open", action="store_true")
    parser.add_argument("--loopback-is-remote", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = Path(args.root).resolve()
    web = root / "web"
    data = Path(args.data).expanduser().resolve()
    if not (web / "index.html").is_file():
        raise SystemExit(f"Missing {web / 'index.html'}")
    data.mkdir(parents=True, exist_ok=True)
    if args.port != 0:
        ready = existing_server(data)
        if ready:
            print(f"COMMONROOM_READY {ready}", flush=True)
            return
    if args.apps:
        roots = [Path(item).expanduser() for item in args.apps]
        extras: list[Path] = []
    else:
        roots = [Path.home() / "Applications"]
        steam = Path("/Applications/Steam.app")
        extras = [steam] if steam.is_dir() else []
    hub = Hub(data, roots, extras, args.dry_open)
    hub.host = args.host
    hub.port = args.port
    hub.loopback_is_remote = args.loopback_is_remote
    hub.save()
    hub.scan_games()
    ip = lan_ip()
    cert, key = ensure_cert(data, [] if ip == "127.0.0.1" else [ip])
    owner = True
    try:
        asyncio.run(serve(hub, web, cert, key))
    finally:
        if owner:
            clear_pid(data)


if __name__ == "__main__":
    main()
