"""Set up Elemental Studio in Home Assistant."""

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
from .direct import DirectBoardClient

_LOGGER = logging.getLogger(__name__)
_PLATFORMS = [Platform.BUTTON]


class ElementalCoordinator(DataUpdateCoordinator[dict[str, str]]):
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

    async def _async_update_data(self) -> dict[str, str]:
        try:
            return await self.api.async_actions()
        except ElementalAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ElementalError as err:
            raise UpdateFailed(str(err)) from err


type ElementalConfigEntry = ConfigEntry[ElementalCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ElementalConfigEntry) -> bool:
    """Set up configured Elemental actions."""
    coordinator = ElementalCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElementalConfigEntry) -> bool:
    """Unload the action buttons."""
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)
