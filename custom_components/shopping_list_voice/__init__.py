"""Shopping List – Voice Input: synced lists of the app as to-do lists in Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api.client import FirebaseAuth, SyncClient
from .api.exceptions import CannotConnect, InvalidAuth
from .const import API_KEY, CONF_REFRESH_TOKEN, CONF_UID, DATABASE_URL
from .coordinator import SyncCoordinator

PLATFORMS: list[Platform] = [Platform.TODO]

ShoppingListVoiceConfigEntry = ConfigEntry[SyncCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ShoppingListVoiceConfigEntry) -> bool:
    session = async_get_clientsession(hass)

    def _store_refresh_token(token: str) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_REFRESH_TOKEN: token})

    auth = FirebaseAuth(session, API_KEY, entry.data[CONF_REFRESH_TOKEN], _store_refresh_token)
    try:
        await auth.id_token()
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except CannotConnect as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = SyncCoordinator(hass, entry, SyncClient(session, auth, DATABASE_URL, entry.data[CONF_UID]))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.async_run_stream(), f"{entry.domain} stream {entry.title}")

    options_at_setup = dict(entry.options)

    async def _async_entry_updated(hass: HomeAssistant, updated: ShoppingListVoiceConfigEntry) -> None:
        # also called when only the stored refresh token changed; reload for new options only
        if dict(updated.options) != options_at_setup:
            await hass.config_entries.async_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ShoppingListVoiceConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
