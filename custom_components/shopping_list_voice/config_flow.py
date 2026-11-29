"""Set-up dialog: sign in with the app's sync account (e-mail + password, used once)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api.client import Login, sign_in
from .api.exceptions import CannotConnect, InvalidAuth
from .const import API_KEY, CONF_COUNT_UP, CONF_REFRESH_TOKEN, CONF_UID, DEFAULT_COUNT_UP, DOMAIN, LOGGER

_EMAIL = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username"))
_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password"))

USER_SCHEMA = vol.Schema({vol.Required(CONF_EMAIL): _EMAIL, vol.Required(CONF_PASSWORD): _PASSWORD})


class ShoppingListVoiceConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _login(self, email: str, password: str) -> tuple[Login | None, dict[str, str]]:
        try:
            login = await sign_in(async_get_clientsession(self.hass), API_KEY, email.strip(), password)
        except InvalidAuth:
            return None, {"base": "invalid_auth"}
        except CannotConnect:
            return None, {"base": "cannot_connect"}
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error during sign-in")
            return None, {"base": "unknown"}
        return login, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            login, errors = await self._login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if login is not None:
                await self.async_set_unique_id(login.uid)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=login.email,
                    data={CONF_EMAIL: login.email, CONF_UID: login.uid, CONF_REFRESH_TOKEN: login.refresh_token},
                )
        suggested = {CONF_EMAIL: user_input[CONF_EMAIL]} if user_input else None
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            login, errors = await self._login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if login is not None:
                await self.async_set_unique_id(login.uid)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry,
                    title=login.email,
                    data_updates={CONF_EMAIL: login.email, CONF_REFRESH_TOKEN: login.refresh_token},
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, {CONF_EMAIL: entry.data.get(CONF_EMAIL, "")}),
            description_placeholders={"email": entry.data.get(CONF_EMAIL, "")},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ShoppingListVoiceOptionsFlow()


class ShoppingListVoiceOptionsFlow(OptionsFlow):
    """Option: count up an item that is already on the list (as the app does by default)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_COUNT_UP,
                    default=self.config_entry.options.get(CONF_COUNT_UP, DEFAULT_COUNT_UP),
                ): bool
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
