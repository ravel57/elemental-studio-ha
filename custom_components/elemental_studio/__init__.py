"""Set up Elemental Studio in Home Assistant."""

from asyncio import Lock
from dataclasses import dataclass, replace
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ElementalAuthError, ElementalClient, ElementalError, parse_origin
from .const import CONF_BOARD_KEY, DOMAIN
from .direct import DirectBoardClient, RGBState

_LOGGER = logging.getLogger(__name__)
_PLATFORMS = [Platform.BUTTON]


@dataclass(frozen=True)
class ElementalData:
    """Controls and current state reported by the configured endpoint."""

    actions: dict[str, str]
    light: RGBState | None = None


class ElementalCoordinator(DataUpdateCoordinator[ElementalData]):
    """Track the action catalog and reachability of Elemental."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=30),
            always_update=False,
        )
        self._state_lock = Lock()
        if CONF_BOARD_KEY in entry.data:
            self.api = DirectBoardClient(
                entry.data[CONF_HOST],
                entry.data[CONF_PORT],
                bytes.fromhex(entry.data[CONF_BOARD_KEY]),
            )
        else:
            self.api = ElementalClient(
                async_get_clientsession(hass),
                parse_origin(entry.data[CONF_URL]),
                entry.data[CONF_TOKEN],
            )

    async def _async_update_data(self) -> ElementalData:
        try:
            async with self._state_lock:
                if isinstance(self.api, DirectBoardClient):
                    catalog = await self.api.async_catalog()
                    light = await self.api.async_read_light(catalog.effects) if catalog.rgb else None
                    return ElementalData(catalog.actions, light)
                return ElementalData(await self.api.async_actions())
        except ElementalAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ElementalError as err:
            raise UpdateFailed(str(err)) from err

    async def async_set_light(
        self,
        is_on: bool,
        rgb: tuple[int, int, int] | None = None,
        brightness: int | None = None,
        effect: int | None = None,
    ) -> None:
        """Publish the state confirmed by the board after changing the light."""
        try:
            async with self._state_lock:
                if (
                    not isinstance(self.api, DirectBoardClient)
                    or not self.last_update_success
                    or self.data.light is None
                ):
                    raise ElementalError("Elemental light is unavailable")
                supports_effects = self.data.light.effect is not None
                if effect is not None and not (supports_effects and 0 <= effect <= self.data.light.effect_max):
                    raise ElementalError("The board graph does not support this effect")
                if rgb is not None and supports_effects and effect is None:
                    effect = 0
                state = await self.api.async_set_light(
                    is_on, rgb, brightness, effects=supports_effects, effect=effect
                )
                self.async_set_updated_data(replace(self.data, light=state))
        except ElementalError:
            await self.async_request_refresh()
            raise


type ElementalConfigEntry = ConfigEntry[ElementalCoordinator]


def _platforms(entry: ElementalConfigEntry) -> list[Platform]:
    return [*_PLATFORMS, Platform.LIGHT] if CONF_BOARD_KEY in entry.data else _PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: ElementalConfigEntry) -> bool:
    """Set up configured Elemental actions."""
    coordinator = ElementalCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElementalConfigEntry) -> bool:
    """Unload the board's entities."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))
