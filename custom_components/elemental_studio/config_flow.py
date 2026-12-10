"""Configure an Elemental Studio network core from Home Assistant."""

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
import voluptuous as vol

from .api import TOKEN, ElementalAuthError, ElementalClient, ElementalError, parse_origin
from .const import DOMAIN


class ElementalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect to a network core and verify the configured actions."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_configure("user", user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_configure("reauth_confirm", user_input)

    async def _async_configure(
        self, step: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry() if step == "reauth_confirm" else None
        fields = {}
        if entry is None:
            fields[vol.Required(CONF_URL)] = TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)
            )
        fields[vol.Required(CONF_TOKEN)] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
        errors = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            url = entry.data[CONF_URL] if entry else user_input[CONF_URL]
            try:
                origin = parse_origin(url)
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            if not TOKEN.fullmatch(token):
                errors[CONF_TOKEN] = "invalid_auth"
            if not errors:
                client = ElementalClient(async_get_clientsession(self.hass), origin, token)
                try:
                    await client.async_actions()
                except ElementalAuthError:
                    errors[CONF_TOKEN] = "invalid_auth"
                except ElementalError:
                    errors["base"] = "cannot_connect"
                else:
                    if entry is not None:
                        return self.async_update_reload_and_abort(
                            entry, data_updates={CONF_TOKEN: token}
                        )
                    url = str(origin)
                    await self.async_set_unique_id(url)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Elemental Studio ({origin.host})",
                        data={CONF_URL: url, CONF_TOKEN: token},
                    )
        return self.async_show_form(step_id=step, data_schema=vol.Schema(fields), errors=errors)
