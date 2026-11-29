"""Firebase Realtime Database REST streaming (Server-Sent Events), without network code.

The stream on ``sync/{uid}.json`` first sends ``put`` with path ``/`` and the whole tree, then
``put``/``patch`` events for every change, e.g. ``{"path": "/lists/Groceries/0", "data": {...}}``.
``keep-alive`` arrives about every 30 s, ``auth_revoked`` when the ID token expired
(reconnect with a fresh token), ``cancel`` when access was denied.

Verified against the live database on 2026-11-29.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any

from .model import Items, normalize_list, normalize_names


@dataclass(frozen=True)
class SseEvent:
    event: str
    data: Any


class SseParser:
    """Feed lines (without line break), get an :class:`SseEvent` at every blank line."""

    def __init__(self) -> None:
        self._event: str | None = None
        self._data: list[str] = []

    def feed(self, line: str) -> SseEvent | None:
        line = line.rstrip("\r\n")
        if line == "":
            if self._event is None and not self._data:
                return None
            event = SseEvent(self._event or "message", self._decode("\n".join(self._data)))
            self._event, self._data = None, []
            return event
        if line.startswith(":"):
            return None
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
        return None

    @staticmethod
    def _decode(text: str) -> Any:
        if text == "":
            return None
        try:
            return json.loads(text)
        except ValueError:
            return text


def _segments(path: str) -> list[str]:
    return [part for part in str(path or "/").split("/") if part != ""]


def _child(container: Any, key: str) -> Any:
    if isinstance(container, dict):
        return container.get(key)
    if isinstance(container, list) and key.isdigit() and int(key) < len(container):
        return container[int(key)]
    return None


def _set_child(container: Any, key: str, value: Any) -> Any:
    """Set ``container[key] = value`` and return the (possibly new) container."""
    if isinstance(container, list) and key.isdigit():
        index = int(key)
        if value is None:
            if index < len(container):
                container[index] = None
            while container and container[-1] is None:
                container.pop()
            return container
        while len(container) <= index:
            container.append(None)
        container[index] = value
        return container
    if isinstance(container, list):
        # a non-numeric key turns a Firebase array into an object
        container = {str(i): v for i, v in enumerate(container) if v is not None}
    elif not isinstance(container, dict):
        container = {}
    if value is None:
        container.pop(key, None)
    else:
        container[key] = value
    return container


def _put(tree: Any, segments: list[str], value: Any) -> Any:
    if not segments:
        return copy.deepcopy(value)
    head, rest = segments[0], segments[1:]
    child = _put(_child(tree, head), rest, value)
    if isinstance(child, (dict, list)) and not child:
        child = None
    result = _set_child(tree if isinstance(tree, (dict, list)) else {}, head, child)
    return result if result else None


def apply_event(tree: Any, event: str, payload: Any) -> Any:
    """Apply a ``put`` or ``patch`` event to the tree, return the new tree."""
    if not isinstance(payload, dict) or event not in ("put", "patch"):
        return tree
    segments = _segments(payload.get("path", "/"))
    data = payload.get("data")
    if event == "put":
        return _put(tree, segments, data)
    if not isinstance(data, dict):
        return tree
    for key, value in data.items():
        tree = _put(tree, segments + _segments(key), value)
    return tree


@dataclass
class Snapshot:
    """What the integration shows: the synced lists in app order."""

    names: list[str] = field(default_factory=list)
    lists: dict[str, Items] = field(default_factory=dict)

    @classmethod
    def from_tree(cls, tree: Any) -> "Snapshot":
        tree = tree if isinstance(tree, dict) else {}
        names = normalize_names(tree.get("list_names"))
        raw_lists = tree.get("lists") if isinstance(tree.get("lists"), dict) else {}
        return cls(names=names, lists={name: normalize_list(raw_lists.get(name)) for name in names})
