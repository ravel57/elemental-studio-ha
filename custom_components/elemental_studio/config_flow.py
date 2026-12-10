"""Connect to an Elemental board or network core from Home Assistant."""

from ipaddress import IPv4Address
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
import voluptuous as vol

from .api import TOKEN, ElementalAuthError, ElementalClient, ElementalError, parse_origin
from .const import CONF_BOARD_KEY, DOMAIN
from .direct import DEFAULT_PORT, DirectBoardClient, UnsupportedBoard


class ElementalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Verify the endpoint and find its configured actions."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["board", "core"])

    async def async_step_board(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                address = IPv4Address(user_input[CONF_HOST].strip())
                if address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF:
                    raise ValueError("Expected a board address")
            except ValueError:
                errors[CONF_HOST] = "invalid_ip"
            key = user_input[CONF_BOARD_KEY].strip()
            if not TOKEN.fullmatch(key):
                errors[CONF_BOARD_KEY] = "invalid_board_key"
            if not errors:
                host = str(address)
                port = user_input[CONF_PORT]
                client = DirectBoardClient(host, port, bytes.fromhex(key))
                try:
                    await client.async_catalog()
                except UnsupportedBoard:
                    errors["base"] = "unsupported_board"
                except ElementalError:
                    errors["base"] = "cannot_connect_board"
                else:
                    await self.async_set_unique_id(f"board:{host}:{port}")
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Elemental ({host})",
                        data={CONF_HOST: host, CONF_PORT: port, CONF_BOARD_KEY: key},
                    )

        return self.async_show_form(
            step_id="board",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST): TextSelector(),
                vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_BOARD_KEY): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }),
            errors=errors,
        )

    async def async_step_core(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_configure_core("core", user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_configure_core("reauth_confirm", user_input)

    async def _async_configure_core(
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
