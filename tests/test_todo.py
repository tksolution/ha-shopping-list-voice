"""To-do entities: display, commands and live updates from the stream."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.shopping_list_voice.api.stream import SseEvent

from .conftest import item

EINKAUF = "todo.einkauf"


async def get_items(hass, entity_id=EINKAUF):
    response = await hass.services.async_call(
        "todo", "get_items", {}, target={"entity_id": entity_id}, blocking=True, return_response=True
    )
    return response[entity_id]["items"]


async def call(hass, service, data, entity_id=EINKAUF):
    await hass.services.async_call("todo", service, data, target={"entity_id": entity_id}, blocking=True)
    await hass.async_block_till_done()


def names(server, list_name="Einkauf"):
    return [("#" if e["type"] == 1 else "") + e["name"] + ("+" if e.get("strike") else "") for e in server.tree["lists"][list_name]]


async def test_entities_and_items(hass, setup_integration) -> None:
    assert hass.states.get(EINKAUF).state == "2"  # open items
    assert hass.states.get("todo.drogerie").state == "0"
    items = await get_items(hass)
    assert [(i["summary"], i["status"]) for i in items] == [
        ("Brot", "needs_action"),
        ("Äpfel", "needs_action"),
        ("Bananen", "completed"),
    ]
    assert items[0]["uid"] == "brot"
    assert items[1]["description"] == "2 kg · €1.99 · Obst"
    assert items[2]["description"] == "Obst"


async def test_add_item(hass, setup_integration, server) -> None:
    await call(hass, "add_item", {"item": "Milch"})
    assert names(server) == ["Milch", "Brot", "#Obst", "Äpfel", "Bananen+"]
    assert hass.states.get(EINKAUF).state == "3"


async def test_add_existing_counts_up_and_reactivates(hass, setup_integration, server) -> None:
    hass.config.language = "de"
    await call(hass, "add_item", {"item": "brot"})
    brot = server.tree["lists"]["Einkauf"][0]
    assert (brot["count"], brot["counttyp"]) == (2, "Stück")
    await call(hass, "add_item", {"item": "Bananen"})
    assert names(server) == ["Brot", "#Obst", "Äpfel", "Bananen"]


async def test_count_up_option_off(hass, config_entry, server) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options={"count_up_existing": False})
    base = "custom_components.shopping_list_voice.api.client"
    with (
        patch(f"{base}.FirebaseAuth.id_token", AsyncMock(return_value="token")),
        patch(f"{base}.SyncClient.async_get_tree", server.get_tree),
        patch(f"{base}.SyncClient.async_stream", server.stream),
        patch(f"{base}.SyncClient.async_modify_list", server.modify),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        await call(hass, "add_item", {"item": "Brot"})
    assert server.tree["lists"]["Einkauf"][0]["count"] == 0


async def test_complete_rename_remove(hass, setup_integration, server) -> None:
    await call(hass, "update_item", {"item": "brot", "status": "completed"})
    assert names(server) == ["Brot+", "#Obst", "Äpfel", "Bananen+"]
    await call(hass, "update_item", {"item": "Äpfel", "rename": "Birnen"})
    assert names(server) == ["Brot+", "#Obst", "Birnen", "Bananen+"]
    assert server.tree["lists"]["Einkauf"][2]["counttyp"] == "kg", "other fields stay"
    await call(hass, "remove_completed_items", {})
    assert names(server) == ["#Obst", "Birnen"]
    await call(hass, "remove_item", {"item": ["birnen"]})
    assert names(server) == ["#Obst"]
    assert hass.states.get(EINKAUF).state == "0"


async def test_rename_to_existing_name_fails(hass, setup_integration, server) -> None:
    with pytest.raises(HomeAssistantError):
        await call(hass, "update_item", {"item": "Brot", "rename": "äpfel"})
    assert names(server) == ["Brot", "#Obst", "Äpfel", "Bananen+"]


async def test_edit_dialog_sends_description_back(hass, setup_integration, server) -> None:
    """The edit dialog always sends the description; unchanged, it must not block renaming or ticking off."""
    await call(hass, "update_item", {"item": "Äpfel", "rename": "Birnen", "description": "2 kg · €1.99 · Obst"})
    assert names(server) == ["Brot", "#Obst", "Birnen", "Bananen+"]
    await call(hass, "update_item", {"item": "Brot", "rename": "Brötchen", "status": "completed", "description": None})
    assert names(server) == ["Brötchen+", "#Obst", "Birnen", "Bananen+"]


async def test_changed_description_is_rejected(hass, setup_integration, server) -> None:
    writes = server.writes
    with pytest.raises(ServiceValidationError):
        await call(hass, "update_item", {"item": "Äpfel", "rename": "Birnen", "description": "3 kg"})
    with pytest.raises(ServiceValidationError):
        await call(hass, "update_item", {"item": "Äpfel", "description": None})
    with pytest.raises(ServiceValidationError):
        await call(hass, "add_item", {"item": "Kaffee", "description": "500 g"})
    assert names(server) == ["Brot", "#Obst", "Äpfel", "Bananen+"]
    assert server.writes == writes, "nothing is written"


async def test_stream_updates_lists_and_entities(hass, setup_integration, server) -> None:
    # a phone crosses off "Brot"
    await server.events.put(SseEvent("patch", {"path": "/lists/Einkauf/0", "data": {"strike": True}}))
    await hass.async_block_till_done()
    assert hass.states.get(EINKAUF).state == "1"

    # a new list is created in the app
    await server.events.put(SseEvent("put", {"path": "/list_names", "data": ["Einkauf", "Drogerie", "Baumarkt"]}))
    await server.events.put(SseEvent("put", {"path": "/lists/Baumarkt", "data": [item("Schrauben")]}))
    await hass.async_block_till_done()
    assert hass.states.get("todo.baumarkt").state == "1"

    # and deleted again
    await server.events.put(SseEvent("put", {"path": "/list_names", "data": ["Einkauf", "Drogerie"]}))
    await hass.async_block_till_done()
    assert hass.states.get("todo.baumarkt") is None


async def test_unload(hass, setup_integration) -> None:
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(EINKAUF).state == "unavailable"
