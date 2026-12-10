"""Expose configured Elemental actions as Home Assistant buttons."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ElementalConfigEntry, ElementalCoordinator
from .api import ElementalError
from .const import CONF_BOARD_KEY, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElementalConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Register existing and newly added actions by their stable IDs."""
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def add_new_actions() -> None:
        new_ids = [action_id for action_id in coordinator.data.actions if action_id not in added]
        added.update(new_ids)
        async_add_entities(
            [ElementalButton(coordinator, entry, action_id) for action_id in new_ids]
        )

    entry.async_on_unload(coordinator.async_add_listener(add_new_actions))
    add_new_actions()


class ElementalButton(CoordinatorEntity[ElementalCoordinator], ButtonEntity):
    """Run a single configured Elemental action."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: ElementalCoordinator, entry: ElementalConfigEntry, action_id: str
    ) -> None:
        super().__init__(coordinator)
        self._action_id = action_id
        self._attr_unique_id = f"{entry.entry_id}_{action_id}"
        self._attr_name = coordinator.data.actions[action_id]
        if CONF_BOARD_KEY in entry.data:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, entry.entry_id)},
                name=entry.title,
                manufacturer="Elemental Studio",
            )

    @property
    def available(self) -> bool:
        return super().available and self._action_id in self.coordinator.data.actions

    @callback
    def _handle_coordinator_update(self) -> None:
        self._attr_name = self.coordinator.data.actions.get(self._action_id, self._attr_name)
        super()._handle_coordinator_update()

    async def async_press(self) -> None:
        try:
            if not self.available:
                raise ElementalError("Elemental action is unavailable")
            await self.coordinator.api.async_press(self._action_id)
        except ElementalError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="press_failed"
            ) from err
