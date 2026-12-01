"""One to-do list entity per synced list of the app."""

from __future__ import annotations

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ShoppingListVoiceConfigEntry
from .api import model
from .const import CONF_COUNT_UP, CONF_UID, DEFAULT_COUNT_UP, DOMAIN, default_unit
from .coordinator import SyncCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ShoppingListVoiceConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    known: dict[str, ShoppingListEntity] = {}

    @callback
    def _sync_entities() -> None:
        """Add entities for new lists, remove those of deleted or renamed lists."""
        names = coordinator.data.names if coordinator.data else []
        new = [ShoppingListEntity(coordinator, entry, name) for name in names if name not in known]
        for entity in new:
            known[entity.list_name] = entity
        if new:
            async_add_entities(new)
        if not coordinator.last_update_success:
            return  # never remove anything while the data is not trustworthy
        entity_registry = er.async_get(hass)
        device_registry = dr.async_get(hass)
        for name in [n for n in known if n not in names]:
            entity = known.pop(name)
            if entity.entity_id and entity_registry.async_get(entity.entity_id):
                entity_registry.async_remove(entity.entity_id)
            else:
                hass.async_create_task(entity.async_remove(force_remove=True))
            device = device_registry.async_get_device(identifiers={(DOMAIN, entity.unique_id)})
            if device:
                device_registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)

    _sync_entities()
    entry.async_on_unload(coordinator.async_add_listener(_sync_entities))


class ShoppingListEntity(CoordinatorEntity[SyncCoordinator], TodoListEntity):
    """A synced list. Its name in Home Assistant is the list name, e.g. ``todo.groceries``."""

    _attr_has_entity_name = True
    _attr_name = None  # the list is the device's main feature
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        # The edit dialog of Home Assistant always sends the description back. Without this feature Home Assistant
        # rejects every save of an item that has one ("Entity does not support setting field: description").
        # The description itself stays read-only, see async_update_todo_item.
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: SyncCoordinator, entry: ShoppingListVoiceConfigEntry, list_name: str) -> None:
        super().__init__(coordinator)
        self.list_name = list_name
        self._attr_unique_id = f"{entry.data[CONF_UID]}_{list_name}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=list_name,
            manufacturer="TK Solution",
            model="Shopping List – Voice Input",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://shopping-app.net/lists/",
        )
        self._count_up = entry.options.get(CONF_COUNT_UP, DEFAULT_COUNT_UP)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data is not None
            and self.list_name in self.coordinator.data.names
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._attr_todo_items = self._build_items()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._attr_todo_items = self._build_items()
        super()._handle_coordinator_update()

    def _build_items(self) -> list[TodoItem] | None:
        if self.coordinator.data is None:
            return None
        items = self.coordinator.data.lists.get(self.list_name, [])
        language = self.hass.config.language if self.hass else None
        currency = self.hass.config.currency if self.hass else None
        return [
            TodoItem(
                summary=entry.name,
                uid=entry.uid,
                status=TodoItemStatus.COMPLETED if entry.done else TodoItemStatus.NEEDS_ACTION,
                description=model.describe(entry, language, currency),
            )
            for entry in model.entries(items)
        ]

    async def _modify(self, modifier: model.Modifier) -> None:
        try:
            await self.coordinator.async_modify_list(self.list_name, modifier)
        except model.ItemNotFound as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="item_not_found",
                translation_placeholders={"list": self.list_name},
            ) from err
        except model.NameExists as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="name_exists",
                translation_placeholders={"name": str(err), "list": self.list_name},
            ) from err
        except model.EmptyName as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="empty_name") from err

    async def async_create_todo_item(self, item: TodoItem) -> None:
        if (item.description or "").strip():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="description_read_only")
        unit = default_unit(self.hass.config.language)
        count_up = self._count_up
        await self._modify(
            lambda items: model.add_item(items, item.summary or "", count_up=count_up, default_unit=unit)
        )

    async def async_update_todo_item(self, item: TodoItem) -> None:
        uid = item.uid or ""
        current = next((i for i in self.todo_items or [] if i.uid == uid), None)
        if current is not None and (item.description or "").strip() != (current.description or "").strip():
            # Quantity, price and category are shown as description but cannot be written back from free text.
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="description_read_only")
        done = None if item.status is None else item.status == TodoItemStatus.COMPLETED
        await self._modify(lambda items: model.update(items, uid, name=item.summary, done=done))

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        wanted = list(uids)
        await self._modify(lambda items: model.remove(items, wanted))
