"""Exchange encrypted Remote protocol datagrams with an Elemental board."""

import asyncio
import json
import re
import socket
import struct
import time

from .api import ElementalError
from .seal import seal, unseal

DEFAULT_PORT = 47814
_INPUT_NAME = re.compile(r"[A-Za-z0-9_./-]{1,31}")
_MANIFEST_PAGE = re.compile(rb"manifest ([0-9]{1,2})/([0-9]{1,2}) ")
_COUNTER_MASK = 0xFFFFFFFF
_TIMEOUT = 1.5
_PULSE_MS = 250


class UnsupportedBoard(ElementalError):
    """The board firmware does not publish an action catalog with button leases."""


class DirectBoardClient:
    """Discover and press board buttons without a network core."""

    def __init__(self, host: str, port: int, key: bytes) -> None:
        self._address = (host, port)
        self._key = key
        self._counter = (time.time_ns() // 1_000_000) & 0x7FFFFFFF
        self._lock = asyncio.Lock()
        self._button_lock = asyncio.Lock()
        self._last_press: dict[str, float] = {}

    async def _exchange(self, command: bytes) -> bytes:
        # Mutations are never repeated after a timeout. A signed stale reply
        # confirms the rejected packet did not run, so resync once.
        loop = asyncio.get_running_loop()
        async with self._lock:
            try:
                async with asyncio.timeout(_TIMEOUT):
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                        sock.setblocking(False)
                        await loop.sock_connect(sock, self._address)
                        for attempt in range(2):
                            self._counter = (self._counter + 1) & _COUNTER_MASK
                            counter = struct.pack("<I", self._counter)
                            await loop.sock_sendall(
                                sock, seal(b"ELR2", self._key, counter + command)
                            )
                            while True:
                                packet = await loop.sock_recv(sock, 2048)
                                reply = unseal(b"ELA2", self._key, packet)
                                if reply is not None and reply[:4] == counter:
                                    break
                            reply = reply[4:]
                            if not reply.startswith(b"stale "):
                                return reply
                            if attempt == 0:
                                last = reply[6:]
                                if not re.fullmatch(rb"[0-9]{1,10}", last):
                                    break
                                self._counter = int(last) & _COUNTER_MASK
            except (OSError, TimeoutError) as err:
                raise ElementalError("No authenticated reply from the board") from err
        raise ElementalError("Could not synchronize the board command counter")

    async def async_actions(self) -> dict[str, str]:
        """Read the board's manifest and expose the same input names as Remote."""
        parts: list[bytes] = []
        total = None
        for page in range(64):
            reply = await self._exchange(f"?manifest {page}".encode("ascii"))
            header = _MANIFEST_PAGE.match(reply)
            if header is None:
                raise UnsupportedBoard("Board does not support manifest queries")
            index, count = map(int, header.groups())
            if index != page or not 1 <= count <= 64 or (total is not None and total != count):
                raise ElementalError("Invalid or changed board manifest")
            total = count
            parts.append(reply[header.end():])
            if page + 1 == count:
                break
        try:
            manifest = json.loads(b"".join(parts))
        except ValueError as err:
            raise ElementalError("Invalid or changed board manifest") from err
        if not isinstance(manifest, dict) or manifest.get("schema") != "elemental.manifest":
            raise UnsupportedBoard("Board does not provide an Elemental manifest")
        if manifest.get("lease") is not True:
            raise UnsupportedBoard("Board does not support timed button presses")
        inputs = manifest.get("in")
        if not isinstance(inputs, list):
            raise ElementalError("Invalid board inputs")
        actions = {}
        for item in inputs:
            if (
                isinstance(item, dict)
                and not item.get("link")
                and isinstance(name := item.get("name"), str)
                and _INPUT_NAME.fullmatch(name)
            ):
                actions[name] = name
        return actions

    async def async_press(self, action_id: str) -> None:
        """Activate a network button and let the board release it on expiry."""
        if not _INPUT_NAME.fullmatch(action_id):
            raise ElementalError("Invalid board input name")
        async with self._button_lock:
            now = asyncio.get_running_loop().time()
            # A second pulse during an active lease only extends it in firmware.
            self._last_press = {
                name: until for name, until in self._last_press.items() if until > now
            }
            if until := self._last_press.get(action_id):
                await asyncio.sleep(until - now)
            command = f"{action_id}=1~{_PULSE_MS}".encode("ascii")
            if await self._exchange(command) != b"ok 1":
                raise ElementalError("Board did not accept the button press")
            self._last_press[action_id] = asyncio.get_running_loop().time() + (_PULSE_MS + 1) / 1000
