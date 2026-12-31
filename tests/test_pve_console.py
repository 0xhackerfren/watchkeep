"""Offline tests for the PVE VNC console driver: protocol, keysyms, guard."""
import asyncio
import importlib.util
import os
import struct
import sys
import unittest
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from watchkeep.pve_console import (  # noqa: E402
    ConsoleError, ConsoleRefused, RfbSession, check_guard, keysym_for_char,
    keysyms_for_combo, typed_keysyms, vnc_auth_response, vnc_des_key,
)
from watchkeep import pve_console  # noqa: E402

try:
    from PIL import Image  # noqa: F401
    _HAS_PIL = True
except ImportError:  # console screenshots need Pillow; protocol tests do not
    _HAS_PIL = False

PASSWORD = "ticket:abc123"
CHALLENGE = bytes(range(16))
WIDTH, HEIGHT = 4, 2


def _pixel(x, y):
    """Little-endian 32bpp with R at shift 16, G at 8, B at 0: stored B,G,R,pad."""
    return bytes([10, y * 100, x * 60, 0])


class FakeRfbWs:
    """Plays a minimal RFB 3.8 server over a websocket-shaped object."""

    def __init__(self, password: str) -> None:
        self.password = password
        self.inbox: deque[bytes] = deque([b"RFB 003.008\n", bytes([1, 2]), CHALLENGE])
        self.sent: list[bytes] = []
        self.auth_ok = False

    async def recv(self) -> bytes:
        if not self.inbox:
            raise ConnectionError("fake server has nothing to send")
        return self.inbox.popleft()

    async def send(self, data: bytes) -> None:
        self.sent.append(bytes(data))
        n = len(self.sent)
        if n == 3:  # auth response
            self.auth_ok = data == vnc_auth_response(self.password, CHALLENGE)
            if not self.auth_ok:
                self.inbox.append(struct.pack(">I", 1) + struct.pack(">I", 4) + b"fail")
                return
            self.inbox.append(struct.pack(">I", 0))
            fmt = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
            self.inbox.append(struct.pack(">HH", WIDTH, HEIGHT) + fmt + struct.pack(">I", 4) + b"test")
        elif n == 6:  # FramebufferUpdateRequest
            body = b"".join(_pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
            header = struct.pack(">BxH", 0, 1) + struct.pack(">HHHHi", 0, 0, WIDTH, HEIGHT, 0)
            self.inbox.append(header + body)

    async def close(self) -> None:
        return None


class KeysymTests(unittest.TestCase):
    def test_printable_ascii_maps_to_code_point(self):
        self.assertEqual(keysym_for_char("a"), 0x61)
        self.assertEqual(keysym_for_char("|"), 0x7C)
        self.assertEqual(keysym_for_char(";"), 0x3B)

    def test_newline_and_tab_are_named_keys(self):
        self.assertEqual(keysym_for_char("\n"), 0xFF0D)
        self.assertEqual(keysym_for_char("\t"), 0xFF09)

    def test_non_latin1_uses_unicode_keysym(self):
        self.assertEqual(keysym_for_char("\u2713"), 0x01000000 | 0x2713)

    def test_combo_modifiers_come_first(self):
        self.assertEqual(keysyms_for_combo("ctrl-c"), [0xFFE3, ord("c")])
        self.assertEqual(keysyms_for_combo("enter"), [0xFF0D])

    def test_unknown_key_name_is_rejected(self):
        with self.assertRaises(ConsoleError):
            keysyms_for_combo("hyper-q")


class _FakeExecutor:
    def __init__(self, entries):
        self._entries = entries

    def _call(self, method, path, query=None, form=None):
        if path == "/api2/json/cluster/resources":
            return self._entries
        raise AssertionError(f"unexpected call {method} {path}")


class BaseResolutionTests(unittest.TestCase):
    def test_lxc_guest_resolves_to_lxc_path_segment(self):
        executor = _FakeExecutor([{"vmid": 131, "type": "lxc"}])
        self.assertEqual(pve_console._base_for(executor, "proxmox", 131), "lxc")

    def test_qemu_guest_resolves_to_qemu_path_segment(self):
        executor = _FakeExecutor([{"vmid": 100, "type": "qemu"}])
        self.assertEqual(pve_console._base_for(executor, "proxmox", 100), "qemu")

    def test_unknown_vmid_fails_closed(self):
        executor = _FakeExecutor([{"vmid": 100, "type": "qemu"}])
        with self.assertRaises(ConsoleError):
            pve_console._base_for(executor, "proxmox", 999)

    def test_unknown_type_fails_closed(self):
        executor = _FakeExecutor([{"vmid": 7, "type": "weird"}])
        with self.assertRaises(ConsoleError):
            pve_console._base_for(executor, "proxmox", 7)


class AuthTests(unittest.TestCase):
    def test_des_key_is_bit_reversed_and_padded(self):
        self.assertEqual(vnc_des_key("A"), bytes([int(f"{0x41:08b}"[::-1], 2)] + [0] * 7))

    def test_response_is_16_bytes(self):
        self.assertEqual(len(vnc_auth_response(PASSWORD, CHALLENGE)), 16)


class GuardTests(unittest.TestCase):
    def test_protected_default_is_refused(self):
        with self.assertRaises(ConsoleRefused):
            check_guard(100, {})

    def test_operator_named_setup_window_allows_protected(self):
        check_guard(100, {"WATCHKEEP_CONSOLE_SETUP_VMIDS": "100"})

    def test_unprotected_vm_is_allowed(self):
        check_guard(131, {})


class RfbProtocolTests(unittest.TestCase):
    @unittest.skipUnless(_HAS_PIL, "Pillow not installed; frame decode tests skip")
    def test_handshake_then_capture_decodes_frame(self):
        async def scenario():
            ws = FakeRfbWs(PASSWORD)
            session = RfbSession(ws, PASSWORD)
            await session._handshake()
            self.assertTrue(ws.auth_ok)
            self.assertEqual((session.width, session.height), (WIDTH, HEIGHT))
            frame = await session.capture(timeout=2.0)
            return frame

        frame = asyncio.run(scenario())
        self.assertEqual(frame.size, (WIDTH, HEIGHT))
        self.assertEqual(frame.getpixel((2, 1)), (120, 100, 10))
        self.assertEqual(frame.getpixel((0, 0)), (0, 0, 10))

    def test_wrong_password_fails_authentication(self):
        async def scenario():
            ws = FakeRfbWs("wrong")
            session = RfbSession(ws, PASSWORD)
            await session._handshake()

        with self.assertRaises(ConsoleError):
            asyncio.run(scenario())

    def test_shifted_symbol_holds_shift_around_the_key(self):
        async def scenario():
            ws = FakeRfbWs(PASSWORD)
            session = RfbSession(ws, PASSWORD)
            await session._handshake()
            await session.type_text("|", delay=0)
            return ws.sent[-4:]

        events = asyncio.run(scenario())
        self.assertEqual(events, [
            struct.pack(">BBHI", 4, 1, 0, 0xFFE1),  # Shift down
            struct.pack(">BBHI", 4, 1, 0, 0x7C),    # '|' down
            struct.pack(">BBHI", 4, 0, 0, 0x7C),    # '|' up
            struct.pack(">BBHI", 4, 0, 0, 0xFFE1),  # Shift up
        ])

    def test_plain_characters_do_not_hold_shift(self):
        self.assertEqual(typed_keysyms("a"), [0x61])
        self.assertEqual(typed_keysyms(";"), [0x3B])
        self.assertEqual(typed_keysyms("A"), [0xFFE1, 0x41])


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install optional MCP SDK v2 to run tool tests")
class TermConsoleMcpTests(unittest.IsolatedAsyncioTestCase):
    """LXC guests use termproxy, not VNC: the MCP surface must expose both."""

    async def _tool_names(self, console_on: bool):
        from watchkeep.mcp_server import build_mcp
        old = os.environ.pop("WATCHKEEP_CONSOLE", None)
        try:
            if console_on:
                os.environ["WATCHKEEP_CONSOLE"] = "1"
            server = build_mcp("fixture")
            tools = server.list_tools()
            if asyncio.iscoroutine(tools):
                tools = await tools
            return {tool.name for tool in tools}
        finally:
            os.environ.pop("WATCHKEEP_CONSOLE", None)
            if old is not None:
                os.environ["WATCHKEEP_CONSOLE"] = old

    async def test_term_tools_register_with_console_switch(self):
        names = await self._tool_names(console_on=True)
        self.assertIn("console_term_type", names)
        self.assertIn("console_term_read", names)
        self.assertIn("console_type", names)

    async def test_term_tools_absent_without_console_switch(self):
        names = await self._tool_names(console_on=False)
        self.assertNotIn("console_term_type", names)
        self.assertNotIn("console_term_read", names)
        self.assertNotIn("console_type", names)

    def test_term_text_tail_truncates_to_limit(self):
        from watchkeep.mcp_server import _term_text_tail
        text = "x" * 9000 + "TAIL"
        tail, truncated = _term_text_tail(text)
        self.assertTrue(truncated)
        self.assertLessEqual(len(tail), 8000)
        self.assertTrue(tail.endswith("TAIL"))
        tail, truncated = _term_text_tail("short")
        self.assertFalse(truncated)
        self.assertEqual(tail, "short")


if __name__ == "__main__":
    unittest.main()
