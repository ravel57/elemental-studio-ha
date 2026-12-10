"""Exchange encrypted Remote protocol datagrams with an Elemental board."""

import asyncio
from dataclasses import dataclass
import json
import math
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
_RGB_CHANNELS = ("ha_red", "ha_green", "ha_blue")
_LIGHT_PORTS = frozenset((*_RGB_CHANNELS, "ha_level", "ha_on"))
_EFFECT_PORT = "ha_effect"
_EFFECT_MAX_PORT = "ha_effect_max"
# Use scene names recognized by Yandex Smart Home. Positions are graph values.
LIGHT_EFFECTS = (
    "off", "Фантазия", "Гирлянда", "Огонь",
    "Тревога", "Алиса", "Ужин", "Джунгли", "Кино", "Неон", "Ночь", "Океан",
    "Вечеринка", "Чтение", "Отдых", "Романтика", "Сирена", "Рассвет", "Закат",
)
_LEGACY_EFFECT_MAX = 3


class UnsupportedBoard(ElementalError):
    """The board firmware does not publish an action catalog with button leases."""


@dataclass(frozen=True)
class BoardCatalog:
    """Controls declared by the board graph."""

    actions: dict[str, str]
    rgb: bool
    effects: bool = False


@dataclass(frozen=True)
class RGBState:
    """The graph's light state in Home Assistant units."""

    is_on: bool
    rgb_color: tuple[int, int, int]
    brightness: int
    effect: int | None = None
    effect_max: int = 0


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

    async def async_catalog(self) -> BoardCatalog:
        """Find the RGB interface or the standalone buttons in the board graph."""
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
        inputs = manifest.get("in")
        if not isinstance(inputs, list):
            raise ElementalError("Invalid board inputs")
        names = self._control_names(inputs)
        outputs = manifest.get("out")
        if isinstance(outputs, list):
            output_names = self._control_names(outputs)
            if _LIGHT_PORTS <= names and _LIGHT_PORTS <= output_names:
                return BoardCatalog({}, True, _EFFECT_PORT in names & output_names)
        if manifest.get("lease") is not True:
            raise UnsupportedBoard("Board does not support timed button presses")
        return BoardCatalog(
            {name: name for name in sorted(names - _LIGHT_PORTS - {_EFFECT_PORT, _EFFECT_MAX_PORT})},
            False,
        )

    @staticmethod
    def _control_names(items: list) -> set[str]:
        return {
            name
            for item in items
            if isinstance(item, dict)
            and not item.get("link")
            and isinstance(name := item.get("name"), str)
            and _INPUT_NAME.fullmatch(name)
        }

    async def async_read_light(self, effects: bool = False) -> RGBState:
        """Read the graph's actual RGB settings from its network indicators."""
        reply = await self._exchange(b"?states")
        heading, _, fields = reply.partition(b" ")
        if heading != b"states":
            raise ElementalError("Invalid board state response")
        values = {}
        for field in fields.split():
            name, separator, value = field.partition(b"=")
            if separator:
                values[name] = value
        effect = None
        effect_max = 0
        try:
            channels = [float(values[name.encode("ascii")]) for name in _RGB_CHANNELS]
            red, green, blue, level, power = (
                *channels, float(values[b"ha_level"]), float(values[b"ha_on"])
            )
            if effects:
                # The original RGB graph has three effects and no limit indicator.
                effect_max = min(
                    len(LIGHT_EFFECTS) - 1,
                    int(values.get(_EFFECT_MAX_PORT.encode("ascii"), _LEGACY_EFFECT_MAX)),
                )
                effect = int(values[_EFFECT_PORT.encode("ascii")])
                if effect_max < 1 or not 0 <= effect <= effect_max:
                    raise ValueError("Invalid graph effect")
        except (KeyError, ValueError) as err:
            raise ElementalError("The RGB graph has not reported all light settings") from err
        if not all(math.isfinite(value) for value in (red, green, blue, level, power)):
            raise ElementalError("Invalid RGB state")

        def to_byte(value: float) -> int:
            return round(255 * min(1.0, max(0.0, value)))

        return RGBState(
            power >= 0.5,
            (to_byte(red), to_byte(green), to_byte(blue)),
            to_byte(level),
            effect,
            effect_max,
        )

    async def async_set_light(
        self,
        is_on: bool,
        rgb: tuple[int, int, int] | None,
        brightness: int | None,
        effects: bool = False,
        effect: int | None = None,
    ) -> RGBState:
        """Set only the requested fields, then read the result after the graph tick."""
        values = {}
        if rgb is not None:
            values.update(zip(_RGB_CHANNELS, (channel / 255 for channel in rgb), strict=True))
        if brightness is not None:
            values["ha_level"] = brightness / 255
        if effect is not None:
            values[_EFFECT_PORT] = effect
        values["ha_on"] = int(is_on)
        message = ";".join(f"{name}={value:.9g}" for name, value in values.items())
        if await self._exchange(message.encode("ascii")) != f"ok {len(values)}".encode("ascii"):
            raise ElementalError("Board did not accept the RGB command")

        for _ in range(3):
            await asyncio.sleep(0.04)
            state = await self.async_read_light(effects)
            if (
                state.is_on == is_on
                and (rgb is None or state.rgb_color == rgb)
                and (brightness is None or state.brightness == brightness)
                and (effect is None or state.effect == effect)
            ):
                return state
        raise ElementalError("The RGB graph did not confirm the requested settings")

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
