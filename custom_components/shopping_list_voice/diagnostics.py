"""Diagnostics download: status only, no list contents, no e-mail, no tokens."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import ShoppingListVoiceConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ShoppingListVoiceConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "lists": len(data.names) if data else None,
        "items_per_list": [len(data.lists.get(name, [])) for name in data.names] if data else None,
        "stream_connected": coordinator.stream_connected,
        "last_event": coordinator.last_event.isoformat() if coordinator.last_event else None,
        "reconnects": coordinator.reconnects,
        "last_update_success": coordinator.last_update_success,
        "options": dict(entry.options),
    }
