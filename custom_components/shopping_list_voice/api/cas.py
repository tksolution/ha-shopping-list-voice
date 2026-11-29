"""Conflict-free writing: compare-and-set with the ETag of the list.

Every change from Home Assistant is a single command ("add milk", "cross off bread"). It is
applied to the *current* server value and written with ``if-match``. If another device was
faster, Firebase answers ``412`` and sends the current value plus its ETag, the command is
applied again on top of that. Nothing written by others is ever overwritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .model import Items, Modifier, normalize_list, to_firebase

MAX_ATTEMPTS = 8


@dataclass(frozen=True)
class Fetched:
    value: Any
    etag: str


@dataclass(frozen=True)
class PutResult:
    ok: bool
    value: Any = None  # current server value when ok is False (412)
    etag: str | None = None


class TooManyConflicts(Exception):
    """The list kept changing while we tried to write."""


Fetch = Callable[[], Awaitable[Fetched]]
Put = Callable[[Any, str], Awaitable[PutResult]]


async def modify(fetch: Fetch, put: Put, modifier: Modifier, attempts: int = MAX_ATTEMPTS) -> Items:
    """Read, modify, write with ``if-match``; repeat on conflict. Returns the written list."""
    current = await fetch()
    value, etag = current.value, current.etag
    for _ in range(attempts):
        new_items = modifier(normalize_list(value))
        result = await put(to_firebase(new_items), etag)
        if result.ok:
            return new_items
        if result.etag is None:
            current = await fetch()
            value, etag = current.value, current.etag
        else:
            value, etag = result.value, result.etag
    raise TooManyConflicts
