"""Fixtures for the Home Assistant tests (pytest-homeassistant-custom-component)."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.shopping_list_voice.api import model
from custom_components.shopping_list_voice.api.stream import SseEvent
from custom_components.shopping_list_voice.const import CONF_REFRESH_TOKEN, CONF_UID, DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def item(name: str, **fields: Any) -> dict[str, Any]:
    return {**model.new_item(name), **fields}


def category(name: str) -> dict[str, Any]:
    return {**model.new_item(name), "type": model.CATEGORY, "color": -16711936}


class FakeServer:
    """In-memory sync/{uid} with a controllable stream.

    Its bound methods replace the SyncClient methods, so they take no client argument.
    """

    def __init__(self, tree: dict[str, Any]) -> None:
        self.tree = tree
        self.events: asyncio.Queue[SseEvent] = asyncio.Queue()
        self.writes = 0

    async def get_tree(self) -> Any:
        return copy.deepcopy(self.tree)  # like a real GET: no shared objects

    def stream(self) -> AsyncIterator[SseEvent]:
        async def events() -> AsyncIterator[SseEvent]:
            while True:
                yield await self.events.get()

        return events()

    async def modify(self, list_name: str, modifier) -> list[dict[str, Any]]:
        items = modifier(model.normalize_list(self.tree.get("lists", {}).get(list_name)))
        self.tree.setdefault("lists", {})[list_name] = items
        self.writes += 1
        return items


@pytest.fixture
def server() -> FakeServer:
    return FakeServer(
        {
            "list_names": ["Einkauf", "Drogerie"],
            "lists": {
                "Einkauf": [
                    item("Brot"),
                    category("Obst"),
                    item("Äpfel", count=2, counttyp="kg", price=1.99),
                    item("Bananen", strike=True),
                ]
            },
        }
    )


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="test@example.com",
        unique_id="uid123",
        data={"email": "test@example.com", CONF_UID: "uid123", CONF_REFRESH_TOKEN: "refresh"},
    )


@pytest.fixture
async def setup_integration(hass, config_entry, server):
    """Set up the integration against the fake server."""
    hass.config.language, hass.config.currency = "en", "EUR"
    config_entry.add_to_hass(hass)
    base = "custom_components.shopping_list_voice.api.client"
    with (
        patch(f"{base}.FirebaseAuth.id_token", AsyncMock(return_value="token")),
        patch(f"{base}.SyncClient.async_get_tree", server.get_tree),
        patch(f"{base}.SyncClient.async_stream", server.stream),
        patch(f"{base}.SyncClient.async_modify_list", server.modify),
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        yield config_entry
