"""Keeps the synced lists of one account up to date (push via the Firebase stream)."""

from __future__ import annotations

import asyncio
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api.cas import TooManyConflicts
from .api.client import SyncClient
from .api.exceptions import AccessDenied, CannotConnect, InvalidAuth
from .api.model import Items, Modifier, to_firebase
from .api.stream import Snapshot, apply_event
from .const import DOMAIN, LOGGER

RECONNECT_MIN = 5
RECONNECT_MAX = 300


class SyncCoordinator(DataUpdateCoordinator[Snapshot]):
    """Data of ``sync/{uid}``. First load per GET, after that every change arrives via the stream."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SyncClient) -> None:
        super().__init__(hass, LOGGER, name=DOMAIN, config_entry=entry, update_interval=None)
        self.client = client
        self._tree: object = None
        self.stream_connected = False
        self.last_event: datetime | None = None
        self.reconnects = 0

    async def _async_update_data(self) -> Snapshot:
        try:
            self._tree = await self.client.async_get_tree()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (CannotConnect, AccessDenied) as err:
            raise UpdateFailed(str(err)) from err
        return Snapshot.from_tree(self._tree)

    def _publish(self) -> None:
        self.async_set_updated_data(Snapshot.from_tree(self._tree))

    async def async_run_stream(self) -> None:
        """Runs as background task of the config entry until it is unloaded."""
        delay = RECONNECT_MIN
        denied_once = False
        while True:
            try:
                revoked = False
                async for event in self.client.async_stream():
                    if event.event in ("put", "patch"):
                        self._tree = apply_event(self._tree, event.event, event.data)
                        self.stream_connected = True
                        self.last_event = dt_util.utcnow()
                        delay = RECONNECT_MIN
                        denied_once = False
                        self._publish()
                    elif event.event == "auth_revoked":
                        # ID token expired (every hour): reconnect right away with a new one
                        await self.client.auth.id_token(force_refresh=True)
                        revoked = True
                        break
                    elif event.event == "cancel":
                        raise AccessDenied("stream cancelled by the database")
                self.stream_connected = False
                if not revoked:
                    LOGGER.debug("Stream closed by the server, reconnecting")
                    await asyncio.sleep(RECONNECT_MIN)
                continue
            except asyncio.CancelledError:
                self.stream_connected = False
                raise
            except InvalidAuth as err:
                self.stream_connected = False
                LOGGER.warning("Login no longer valid (%s), please sign in again", err)
                self.async_set_update_error(err)
                self.config_entry.async_start_reauth(self.hass)
                return
            except AccessDenied as err:
                self.stream_connected = False
                if not denied_once:
                    denied_once = True
                    try:
                        await self.client.auth.id_token(force_refresh=True)
                    except InvalidAuth as auth_err:
                        self.async_set_update_error(auth_err)
                        self.config_entry.async_start_reauth(self.hass)
                        return
                    except CannotConnect:
                        pass
                    continue
                LOGGER.error("Access to the lists denied: %s", err)
                self.async_set_update_error(err)
            except CannotConnect as err:
                self.stream_connected = False
                LOGGER.debug("Stream interrupted: %s", err)
                self.async_set_update_error(err)
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)

    async def async_modify_list(self, list_name: str, modifier: Modifier) -> Items:
        """Apply a command to one list, conflict-free, and show the result right away."""
        if self.data is None or list_name not in self.data.names:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="list_not_found",
                translation_placeholders={"list": list_name},
            )
        try:
            items = await self.client.async_modify_list(list_name, modifier)
        except InvalidAuth as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="auth_failed") from err
        except (CannotConnect, AccessDenied, TooManyConflicts) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err
        # the stream will confirm this in a moment; show it immediately
        self._tree = apply_event(self._tree, "put", {"path": f"/lists/{list_name}", "data": to_firebase(items)})
        self._publish()
        return items
