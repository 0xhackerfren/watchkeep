"""Drive a VM's VNC console through the Proxmox API (no direct guest network path).

Operator exception, November 29, 2026 (AGENTS.md rule 1): this is the sanctioned
path for interactive guest CLI work, used for pfSense setup mode and for VMs the
agent creates. Every action is journaled with a hash of any typed text (never
the text itself), and screenshots are written outside the repository.

Guard (AGENTS.md rule 3): VMIDs in WATCHKEEP_PROTECTED_VMIDS (default "100",
pfSense) are refused unless the operator has named them in
WATCHKEEP_CONSOLE_SETUP_VMIDS for an approved setup window. The agent cannot
set these variables; the operator sets them in the MCP config.

Protocol: PVE vncproxy -> vncwebsocket (RFB 3.8 over websocket, VNC auth with
the ticket as password), Raw encoding only, raw X keysyms for input.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
import struct
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

try:  # Pillow is only needed for console screenshots (the optional surface)
    from PIL import Image
except ImportError:  # pragma: no cover - exercised on minimal installs
    Image = None

try:  # cryptography >= 48 moved TripleDES into the decrepit namespace
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
except ImportError:  # pragma: no cover - older cryptography
    TripleDES = algorithms.TripleDES

MAX_TEXT_CHARS = 4096
MAX_SETTLE_SECONDS = 60.0
DEFAULT_KEY_DELAY = 0.04
# The guest drains keystrokes slowly (about 20 to 30 per second on pfSense). Closing
# the session before it drains silently drops the tail of a long line, so we wait
# for the guest to catch up in proportion to the characters typed.
DRAIN_SECONDS_BASE = 0.5
DRAIN_SECONDS_PER_CHAR = 0.05

NAMED_KEYSYMS = {
    "enter": 0xFF0D, "return": 0xFF0D, "esc": 0xFF1B, "escape": 0xFF1B,
    "tab": 0xFF09, "backspace": 0xFF08, "delete": 0xFFFF, "space": 0x20,
    "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
    "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56,
    "ctrl": 0xFFE3, "shift": 0xFFE1, "alt": 0xFFE9,
    "f1": 0xFFBE, "f2": 0xFFBF, "f3": 0xFFC0, "f4": 0xFFC1, "f10": 0xFFC7,
}
MODIFIERS = {"ctrl", "shift", "alt"}


class ConsoleError(RuntimeError):
    """The console session failed; the message is safe to show."""


class ConsoleRefused(ConsoleError):
    """The guard refused the request before any connection was made."""


def keysym_for_char(ch: str) -> int:
    """X keysym for one character. Latin-1 keysyms equal code points."""
    if ch == "\n" or ch == "\r":
        return 0xFF0D
    if ch == "\t":
        return 0xFF09
    cp = ord(ch)
    if 0x20 <= cp <= 0xFF:
        return cp
    return 0x01000000 | cp


SHIFTED_US_CHARS = frozenset('~!@#$%^&*()_+{}|:"<>?')
KEYSYM_SHIFT = 0xFFE1


def typed_keysyms(ch: str) -> list[int]:
    """Keysyms for one typed character, holding Shift when a US keyboard needs it.

    QEMU maps shifted symbols such as '|' to the unshifted key unless Shift is
    held explicitly, so the guest received '\\' instead of '|'.
    """
    sym = keysym_for_char(ch)
    if ch in SHIFTED_US_CHARS or ch.isupper():
        return [KEYSYM_SHIFT, sym]
    return [sym]


def keysyms_for_combo(spec: str) -> list[int]:
    """Parse 'ctrl-c' or 'enter' into keysyms: modifiers first, then the key."""
    parts = [p.strip().lower() for p in spec.split("-") if p.strip()]
    if not parts:
        raise ConsoleError("empty key specification")
    syms: list[int] = []
    for part in parts:
        if part in NAMED_KEYSYMS:
            syms.append(NAMED_KEYSYMS[part])
        elif len(part) == 1:
            syms.append(keysym_for_char(part))
        else:
            raise ConsoleError(f"unknown key name: {part}")
    return syms


def vnc_des_key(password: str) -> bytes:
    """VNC auth key: password truncated/padded to 8 bytes, each byte bit-reversed."""
    raw = password.encode("latin-1", "replace")[:8].ljust(8, b"\x00")
    return bytes(int(f"{b:08b}"[::-1], 2) for b in raw)


def vnc_auth_response(password: str, challenge: bytes) -> bytes:
    key = vnc_des_key(password)
    enc = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()
    return enc.update(challenge) + enc.finalize()


def parse_vmids(value: str) -> set[int]:
    out: set[int] = set()
    for item in value.split(","):
        item = item.strip()
        if item:
            out.add(int(item))
    return out


def check_guard(vmid: int, environ: dict[str, str] | None = None) -> None:
    env = os.environ if environ is None else environ
    protected = parse_vmids(env.get("WATCHKEEP_PROTECTED_VMIDS", "100"))
    approved = parse_vmids(env.get("WATCHKEEP_CONSOLE_SETUP_VMIDS", ""))
    if vmid in protected and vmid not in approved:
        raise ConsoleRefused(
            f"VM {vmid} is protected; the operator must name it in "
            "WATCHKEEP_CONSOLE_SETUP_VMIDS for an approved setup window"
        )


class _Stream:
    """Turns websocket messages into an exact-length byte reader."""

    def __init__(self, ws) -> None:
        self._ws = ws
        self._buf = bytearray()

    async def read(self, n: int) -> bytes:
        while len(self._buf) < n:
            msg = await self._ws.recv()
            self._buf += msg.encode() if isinstance(msg, str) else msg
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out


class RfbSession:
    def __init__(self, ws, password: str) -> None:
        self._ws = ws
        self._password = password
        self._io = _Stream(ws)
        self.width = self.height = 0
        self.bpp = 32
        self.big_endian = False
        self.shifts = (16, 8, 0)

    @classmethod
    async def open(cls, url: str, ticket: str, token: str, ctx: ssl.SSLContext):
        import websockets

        ws = await websockets.connect(url, ssl=ctx, max_size=None, compression=None,
                                      additional_headers={"Authorization": "PVEAPIToken=" + token})
        session = cls(ws, ticket)
        try:
            await session._handshake()
        except BaseException:
            await ws.close()
            raise
        return session

    async def _handshake(self) -> None:
        io = self._io
        version = await io.read(12)
        if not version.startswith(b"RFB "):
            raise ConsoleError("not an RFB server")
        await self._ws.send(b"RFB 003.008\n")
        count = (await io.read(1))[0]
        if count == 0:
            reason = await self._read_reason()
            raise ConsoleError(f"server refused the session: {reason}")
        types = await io.read(count)
        if 2 in types:
            await self._ws.send(bytes([2]))
            challenge = await io.read(16)
            await self._ws.send(vnc_auth_response(self._password, challenge))
            result = struct.unpack(">I", await io.read(4))[0]
            if result != 0:
                raise ConsoleError(f"VNC authentication failed: {await self._read_reason()}")
        elif 1 in types:
            # LXC consoles gate on the websocket ticket alone and offer only
            # security type None; the transport is already authenticated.
            await self._ws.send(bytes([1]))
        else:
            raise ConsoleError("server did not offer VNC authentication")
        await self._ws.send(bytes([1]))  # ClientInit: shared
        self.width, self.height = struct.unpack(">HH", await io.read(4))
        fmt = await io.read(16)
        self.bpp, _depth, big, _true = fmt[0], fmt[1], fmt[2], fmt[3]
        self.big_endian = bool(big)
        rmax, gmax, bmax = struct.unpack(">HHH", fmt[4:10])
        self.shifts = (fmt[10], fmt[11], fmt[12])
        name_len = struct.unpack(">I", await io.read(4))[0]
        await io.read(name_len)
        if self.bpp != 32 or self.big_endian:
            raise ConsoleError(f"unsupported pixel format: bpp={self.bpp} big={self.big_endian}")
        # Raw encoding only: simple, deterministic, and enough for a text console.
        await self._ws.send(struct.pack(">BBHi", 2, 0, 1, 0))

    async def _read_reason(self) -> str:
        length = struct.unpack(">I", await self._io.read(4))[0]
        return (await self._io.read(min(length, 512))).decode("utf-8", "replace")

    async def key(self, keysym: int, down: bool) -> None:
        await self._ws.send(struct.pack(">BBHI", 4, 1 if down else 0, 0, keysym))

    async def press(self, keysyms: list[int], delay: float = DEFAULT_KEY_DELAY) -> None:
        held = [k for k in keysyms]
        for k in held[:-1]:
            await self.key(k, True)
        if held:
            await self.key(held[-1], True)
            await self.key(held[-1], False)
        for k in reversed(held[:-1]):
            await self.key(k, False)
        await asyncio.sleep(delay)

    async def type_text(self, text: str, delay: float = DEFAULT_KEY_DELAY) -> None:
        for ch in text:
            await self.press(typed_keysyms(ch), delay)

    def _to_image(self, data: bytes, w: int, h: int) -> Image.Image:
        view = memoryview(data)
        bands = []
        for shift in self.shifts:
            idx = shift // 8
            bands.append(Image.frombytes("L", (w, h), bytes(view[idx::4])))
        return Image.merge("RGB", bands)

    async def capture(self, timeout: float = 15.0) -> Image.Image:
        """Request a full update and return the assembled frame."""
        await self._ws.send(struct.pack(">BBHHHH", 3, 0, 0, 0, self.width, self.height))
        canvas = Image.new("RGB", (self.width, self.height))
        covered = 0
        deadline = time.monotonic() + timeout
        while covered < self.width * self.height:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConsoleError("timed out waiting for a full framebuffer update")
            mtype = (await asyncio.wait_for(self._io.read(1), remaining))[0]
            if mtype == 0:  # FramebufferUpdate
                await self._io.read(1)
                nrects = struct.unpack(">H", await self._io.read(2))[0]
                for _ in range(nrects):
                    x, y, rw, rh, enc = struct.unpack(">HHHHi", await self._io.read(12))
                    if enc != 0:
                        raise ConsoleError(f"unsupported encoding from server: {enc}")
                    tile = self._to_image(await self._io.read(rw * rh * 4), rw, rh)
                    canvas.paste(tile, (x, y))
                    covered += rw * rh
            elif mtype == 1:  # SetColourMapEntries
                await self._io.read(1)
                _first, n = struct.unpack(">HH", await self._io.read(4))
                await self._io.read(6 * n)
            elif mtype == 2:  # Bell
                pass
            elif mtype == 3:  # ServerCutText
                await self._io.read(3)
                await self._io.read(struct.unpack(">I", await self._io.read(4))[0])
            else:
                raise ConsoleError(f"unexpected server message type {mtype}")
        return canvas

    async def close(self) -> None:
        await self._ws.close()


def _journal(journal: Path | None, record: dict) -> None:
    if journal is None:
        return
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def console_dir() -> Path:
    override = os.environ.get("WATCHKEEP_CONSOLE_DIR", "")
    return Path(override) if override else Path.home() / ".watchkeep" / "consoles"


def _build_url(executor, node: str, vmid: int, port: int, ticket: str, base: str) -> str:
    host = urlsplit(executor.endpoint).netloc
    return (f"wss://{host}/api2/json/nodes/{node}/{base}/{vmid}/vncwebsocket"
            f"?port={port}&vncticket={quote(ticket, safe='')}")


def _base_for(executor, node: str, vmid: int) -> str:
    """Resolve the API path segment ('qemu' or 'lxc') for a guest from the cluster.

    The caller supplies only an integer VMID; the path segment comes from the
    node's own inventory, never from user input.
    """
    entries = executor._call("GET", "/api2/json/cluster/resources", query={"type": "vm"})
    if not isinstance(entries, list):
        raise ConsoleError("guest type lookup failed")
    for entry in entries:
        if isinstance(entry, dict) and entry.get("vmid") == vmid:
            kind = str(entry.get("type", ""))
            if kind in ("qemu", "lxc"):
                return kind
            raise ConsoleError(f"unsupported guest type for {vmid}")
    raise ConsoleError(f"guest {vmid} not found in cluster inventory")


def run_actions(vmid: int, actions: list[tuple[str, object]], *,
                settle_seconds: float = 2.0, journal: Path | None = None,
                environ: dict[str, str] | None = None) -> dict:
    """Run a sequence of console actions in one session and capture the result.

    actions: ("text", str) | ("key", "ctrl-c") | ("wait", seconds)
    The guard is checked first; nothing connects for a refused VMID.
    """
    env = dict(os.environ) if environ is None else environ
    check_guard(vmid, env)
    if Image is None:
        raise ConsoleError(
            "console screenshots require Pillow; install it to use the "
            "console surface (pip install pillow)")
    settle = max(0.0, min(float(settle_seconds), MAX_SETTLE_SECONDS))
    for op, value in actions:
        if op == "text" and len(str(value)) > MAX_TEXT_CHARS:
            raise ConsoleError(f"text longer than {MAX_TEXT_CHARS} characters")

    from watchkeep.executor.proxmox_provision import ProxmoxProvisionExecutor

    executor = ProxmoxProvisionExecutor.from_env()
    node = env.get("WATCHKEEP_PROXMOX_NODE", "")
    token = env.get("PROXMOX_VE_API_TOKEN", "")
    ca = env.get("WATCHKEEP_PROXMOX_CA_FILE", "")
    if not node or not token or not ca:
        raise ConsoleError("WATCHKEEP_PROXMOX_NODE, PROXMOX_VE_API_TOKEN and WATCHKEEP_PROXMOX_CA_FILE are required")
    base = _base_for(executor, node, vmid)
    proxy = executor._call("POST", f"/api2/json/nodes/{node}/{base}/{vmid}/vncproxy", query={})
    ctx = ssl.create_default_context(cafile=ca)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    url = _build_url(executor, node, vmid, int(proxy["port"]), proxy["ticket"], base)

    journal_steps: list[dict] = []
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    shot_path = console_dir() / f"vm{vmid}-{stamp}.png"

    typed_chars = 0

    async def go() -> Image.Image:
        nonlocal typed_chars
        session = await RfbSession.open(url, proxy["ticket"], token, ctx)
        try:
            for op, value in actions:
                if op == "text":
                    await session.type_text(str(value))
                    typed_chars += len(str(value))
                    digest = hashlib.sha256(str(value).encode("utf-8")).hexdigest()
                    journal_steps.append({"op": "text", "chars": len(str(value)), "sha256": digest})
                elif op == "key":
                    await session.press(keysyms_for_combo(str(value)))
                    journal_steps.append({"op": "key", "key": str(value)})
                elif op == "wait":
                    await asyncio.sleep(max(0.0, min(float(value), MAX_SETTLE_SECONDS)))
                    journal_steps.append({"op": "wait", "seconds": float(value)})
                else:
                    raise ConsoleError(f"unknown action: {op}")
            drain = DRAIN_SECONDS_BASE + DRAIN_SECONDS_PER_CHAR * typed_chars
            await asyncio.sleep(min(drain, MAX_SETTLE_SECONDS) + settle)
            return await session.capture()
        finally:
            await session.close()

    image = asyncio.run(go())
    shot_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(shot_path, format="PNG")
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": "console_action",
        "vmid": vmid,
        "steps": journal_steps,
        "screenshot": str(shot_path),
    }
    _journal(journal, record)
    return {"screenshot": str(shot_path), "steps": len(journal_steps), "vmid": vmid}


MAX_TERM_BUFFER_BYTES = 65_536
TERM_COLS, TERM_ROWS = 120, 40


def _term_frame(kind: int, payload: bytes) -> bytes:
    return f"{kind}:{len(payload)}:".encode("ascii") + payload


class TermSession:
    """PVE termproxy websocket session: the xterm.js text-console protocol.

    In-socket auth first ('{user}:{ticket}\n' -> 'OK'), then input frames
    '0:{len}:{bytes}', resize frames '1:{cols}:{rows}:', keep-alive '2'.
    Server output arrives as binary frames; some builds prefix a channel
    byte (0 data / 1 stderr), so a leading 0 or 1 on a multi-byte frame is
    stripped before decoding.
    """

    def __init__(self, ws, loop) -> None:
        self._ws = ws
        self._loop = loop
        self.buffer = bytearray()
        self.dead = False

    @classmethod
    async def open(cls, url: str, user: str, ticket: str, token: str,
                   ctx: ssl.SSLContext) -> "TermSession":
        import websockets

        ws = await websockets.connect(url, ssl=ctx, max_size=None, compression=None,
                                      subprotocols=["binary"],
                                      additional_headers={"Authorization": "PVEAPIToken=" + token})
        session = cls(ws, asyncio.get_running_loop())
        try:
            await ws.send(f"{user}:{ticket}\n".encode("utf-8"))
            reply = await asyncio.wait_for(ws.recv(), timeout=10)
            text = reply.decode("utf-8", "replace") if isinstance(reply, bytes) else str(reply)
            if not text.startswith("OK"):
                raise ConsoleError("console auth not accepted")
            if len(text) > 2:
                session._absorb(text[2:].encode("utf-8"))
        except BaseException:
            await ws.close()
            raise
        return session

    def _absorb(self, data: bytes) -> None:
        for chunk in data:
            self.buffer.append(chunk)
        if len(self.buffer) > MAX_TERM_BUFFER_BYTES:
            del self.buffer[:len(self.buffer) - MAX_TERM_BUFFER_BYTES]

    async def pump(self, seconds: float) -> None:
        """Collect server output for a fixed window; never raises on idle."""
        end = self._loop.time() + max(0.0, seconds)
        while True:
            remaining = end - self._loop.time()
            if remaining <= 0 or self.dead:
                return
            try:
                frame = await asyncio.wait_for(self._ws.recv(), timeout=remaining)
            except (asyncio.TimeoutError, TimeoutError):
                return
            except Exception:
                self.dead = True
                return
            if isinstance(frame, str):
                self._absorb(frame.encode("utf-8"))
                continue
            if len(frame) > 1 and frame[0] in (0, 1):
                frame = frame[1:]
            self._absorb(frame)

    async def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        if len(payload) > MAX_TEXT_CHARS:
            raise ConsoleError(f"text longer than {MAX_TEXT_CHARS} characters")
        await self._ws.send(_term_frame(0, payload))

    async def resize(self, cols: int = TERM_COLS, rows: int = TERM_ROWS) -> None:
        await self._ws.send(f"1:{cols}:{rows}:".encode("ascii"))

    async def keepalive(self) -> None:
        await self._ws.send(b"2")

    async def close(self) -> None:
        try:
            await self._ws.close()
        except Exception:
            pass


def run_term_actions(vmid: int, actions: list[tuple[str, object]], *,
                     journal: Path | None = None,
                     environ: dict[str, str] | None = None) -> dict:
    """Run console actions through the term websocket and return the text seen.

    Same guard and journaling contract as run_actions; the result is the
    terminal text observed after the actions, truncated to the buffer cap.
    """
    env = dict(os.environ) if environ is None else environ
    check_guard(vmid, env)
    for op, value in actions:
        if op == "text" and len(str(value)) > MAX_TEXT_CHARS:
            raise ConsoleError(f"text longer than {MAX_TEXT_CHARS} characters")

    from watchkeep.executor.proxmox_provision import ProxmoxProvisionExecutor

    executor = ProxmoxProvisionExecutor.from_env()
    node = env.get("WATCHKEEP_PROXMOX_NODE", "")
    token = env.get("PROXMOX_VE_API_TOKEN", "")
    ca = env.get("WATCHKEEP_PROXMOX_CA_FILE", "")
    if not node or not token or not ca:
        raise ConsoleError("WATCHKEEP_PROXMOX_NODE, PROXMOX_VE_API_TOKEN and WATCHKEEP_PROXMOX_CA_FILE are required")
    base = _base_for(executor, node, vmid)
    if base != "lxc":
        raise ConsoleError("term console applies to LXC guests only")
    proxy = executor._call("POST", f"/api2/json/nodes/{node}/lxc/{vmid}/termproxy", query={})
    ctx = ssl.create_default_context(cafile=ca)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    host = urlsplit(executor.endpoint).netloc
    url = (f"wss://{host}/api2/json/nodes/{node}/lxc/{vmid}/vncwebsocket"
           f"?port={int(proxy['port'])}&vncticket={quote(proxy['ticket'], safe='')}")

    journal_steps: list[dict] = []

    async def go() -> str:
        session = await TermSession.open(url, str(proxy["user"]), proxy["ticket"], token, ctx)
        try:
            await session.resize()
            for op, value in actions:
                if op == "text":
                    await session.send_text(str(value))
                    journal_steps.append({"op": "text", "chars": len(str(value)),
                                          "sha256": hashlib.sha256(str(value).encode("utf-8")).hexdigest()})
                elif op == "key":
                    if str(value) != "enter":
                        raise ConsoleError("term console supports the enter key only")
                    await session.send_text("\n")
                    journal_steps.append({"op": "key", "key": "enter"})
                elif op == "wait":
                    await session.pump(max(0.0, min(float(value), MAX_SETTLE_SECONDS)))
                    journal_steps.append({"op": "wait", "seconds": float(value)})
                else:
                    raise ConsoleError(f"unknown action: {op}")
            await session.pump(1.5)
            return bytes(session.buffer).decode("utf-8", "replace")
        finally:
            await session.close()

    text = asyncio.run(go())
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": "console_term_action",
        "vmid": vmid,
        "steps": journal_steps,
        "output_bytes": len(text),
        "output_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    _journal(journal, record)
    return {"text": text, "steps": len(journal_steps), "vmid": vmid}
