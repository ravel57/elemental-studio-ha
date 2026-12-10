"""Expose the board's RGB graph as one light in Home Assistant."""

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ElementalConfigEntry, ElementalCoordinator
from .api import ElementalError
from .const import DOMAIN
from .direct import LIGHT_EFFECTS

_EFFECT_ALIASES = {"Радуга на всю ленту": "Фантазия", "Радуга бегущая": "Гирлянда"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElementalConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Register the light when the board reports an RGB graph."""
    coordinator = entry.runtime_data
    added = False

    @callback
    def add_light() -> None:
        nonlocal added
        if not added and coordinator.data.light is not None:
            added = True
            async_add_entities([ElementalLight(coordinator, entry.entry_id)])

    entry.async_on_unload(coordinator.async_add_listener(add_light))
    add_light()


class ElementalLight(CoordinatorEntity[ElementalCoordinator], LightEntity):
    """An RGB light that reads back its settings from the board."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}

    def __init__(self, coordinator: ElementalCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_rgb"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Elemental Studio",
            manufacturer="Elemental Studio",
        )

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.light is not None

    @property
    def is_on(self) -> bool | None:
        state = self.coordinator.data.light
        return state.is_on if state is not None else None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        state = self.coordinator.data.light
        return state.rgb_color if state is not None else None

    @property
    def brightness(self) -> int | None:
        state = self.coordinator.data.light
        return state.brightness if state is not None else None

    @property
    def effect(self) -> str | None:
        state = self.coordinator.data.light
        return LIGHT_EFFECTS[state.effect] if state is not None and state.effect is not None else None

    @property
    def effect_list(self) -> list[str] | None:
        state = self.coordinator.data.light
        return list(LIGHT_EFFECTS[:state.effect_max + 1]) if state is not None and state.effect_max else None

    @property
    def supported_features(self) -> LightEntityFeature:
        return LightEntityFeature.EFFECT if self.effect is not None else LightEntityFeature(0)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_light(
            True, kwargs.get(ATTR_RGB_COLOR), kwargs.get(ATTR_BRIGHTNESS), kwargs.get(ATTR_EFFECT)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_light(False)

    async def _set_light(
        self,
        is_on: bool,
        rgb: tuple[int, int, int] | None = None,
        brightness: int | None = None,
        effect: str | None = None,
    ) -> None:
        effect_id = None
        if effect is not None:
            try:
                effect_id = LIGHT_EFFECTS.index(_EFFECT_ALIASES.get(effect, effect))
            except ValueError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="unknown_effect"
                ) from err
        try:
            await self.coordinator.async_set_light(is_on, rgb, brightness, effect_id)
        except ElementalError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="light_failed"
            ) from err
