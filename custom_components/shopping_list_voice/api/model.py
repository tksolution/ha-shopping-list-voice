"""Data model of a synced list, exactly as the Android app and the web app write it.

A list lives at ``sync/{uid}/lists/{list name}`` as a JSON array of flat entries:

- ``type`` 0 = item, ``type`` 1 = category header (applies to all following items)
- ``strike`` = crossed off, ``visible`` = False while its category is folded in the app
- ``count`` / ``counttyp`` = quantity and unit (unit ``"null"`` as a *string* means no unit)
- ``price``, ``color`` (Android ARGB int), ``checked`` (selection mode, not a change), ``id`` (-1, local only)

Items have no stable id across devices. The apps identify an entry by type plus its name
compared case-insensitively, so this module keeps names unique per list the same way the app
does when something is added twice.

Pure Python, no Home Assistant or network imports, so it can be unit tested anywhere.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable

ITEM = 0
CATEGORY = 1

Items = list[dict[str, Any]]


class ItemNotFound(Exception):
    """The entry addressed by a uid is no longer in the list."""


class NameExists(Exception):
    """Renaming would create a second entry with the same name."""


class EmptyName(ValueError):
    """An item name must contain something other than spaces."""


def normalize_list(raw: Any) -> Items:
    """Return the entries of a list as a clean Python list.

    Firebase returns arrays either as JSON arrays or, if there are gaps, as objects with
    numeric keys; an empty list is ``None``. Entries without a name are dropped, the same
    way the web app's ``copyList`` does. Unknown fields are kept untouched.
    """
    if raw is None:
        return []
    if isinstance(raw, dict):
        try:
            ordered = sorted(((int(k), v) for k, v in raw.items()), key=lambda kv: kv[0])
        except (TypeError, ValueError):
            return []
        raw = [v for _, v in ordered]
    if not isinstance(raw, list):
        return []
    return [
        dict(entry)
        for entry in raw
        if isinstance(entry, dict) and str(entry.get("name") or "") != ""
    ]


def normalize_names(raw: Any) -> list[str]:
    """Return ``list_names`` as an ordered list of unique strings."""
    if isinstance(raw, dict):
        try:
            raw = [v for _, v in sorted(((int(k), v) for k, v in raw.items()), key=lambda kv: kv[0])]
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for value in raw:
        if isinstance(value, str) and value != "" and value not in names:
            names.append(value)
    return names


def _type(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("type") or 0)
    except (TypeError, ValueError):
        return ITEM


def _lower(name: Any) -> str:
    return str(name).lower()


def _number(value: Any) -> float:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number else 0.0  # NaN -> 0


def _clean_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def unit_of(entry: dict[str, Any]) -> str | None:
    unit = entry.get("counttyp")
    if unit is None or unit == "null":
        return None
    unit = str(unit).strip()
    return unit or None


@dataclass(frozen=True)
class Entry:
    """One item as Home Assistant sees it."""

    uid: str
    name: str
    done: bool
    count: float
    unit: str | None
    price: float
    category: str | None


def entries(items: Items) -> list[Entry]:
    """Items of a list in display order, with the category they belong to.

    The uid is the lower-case name (the key the apps use). Old data written by the web app
    can contain the same name twice; later duplicates get ``#2``, ``#3`` so every uid in
    Home Assistant stays unique.
    """
    result: list[Entry] = []
    seen: dict[str, int] = {}
    category: str | None = None
    for entry in items:
        if _type(entry) == CATEGORY:
            category = str(entry.get("name"))
            continue
        if _type(entry) != ITEM:
            continue
        base = _lower(entry.get("name"))
        seen[base] = seen.get(base, 0) + 1
        uid = base if seen[base] == 1 else f"{base}#{seen[base]}"
        result.append(
            Entry(
                uid=uid,
                name=str(entry.get("name")),
                done=bool(entry.get("strike")),
                count=_number(entry.get("count")),
                unit=unit_of(entry),
                price=_number(entry.get("price")),
                category=category,
            )
        )
    return result


def _index_of_uid(items: Items, uid: str) -> int:
    seen: dict[str, int] = {}
    for index, entry in enumerate(items):
        if _type(entry) != ITEM:
            continue
        base = _lower(entry.get("name"))
        seen[base] = seen.get(base, 0) + 1
        current = base if seen[base] == 1 else f"{base}#{seen[base]}"
        if current == uid:
            return index
    raise ItemNotFound(uid)


def _index_of_name(items: Items, name: str) -> int | None:
    wanted = _lower(name)
    for index, entry in enumerate(items):
        if _type(entry) == ITEM and _lower(entry.get("name")) == wanted:
            return index
    return None


def new_item(name: str) -> dict[str, Any]:
    """A new entry in the format of ``website/src/lib/syncItem.ts`` (``newItem`` + ``counttyp``)."""
    return {
        "checked": False,
        "color": 0,
        "count": 0,
        "counttyp": "null",
        "id": -1,
        "name": name,
        "price": 0,
        "strike": False,
        "type": ITEM,
        "visible": True,
    }


def _clean_name(name: str) -> str:
    cleaned = " ".join(str(name).split())
    if not cleaned:
        raise EmptyName(name)
    return cleaned


def add_item(items: Items, name: str, *, count_up: bool = True, default_unit: str = "Piece") -> Items:
    """Add an item the way the app does with its default settings.

    - new name: insert at the top, without category (like the web app)
    - name exists and is crossed off: make it active again (app setting "reactivate", default on)
    - name exists and is open: raise the count, 0 -> 2, otherwise +1, and use the default unit
      if there is none yet (app setting "increase count", default on; ``count_up=False`` skips it)

    See ``MainListActivity.insertItems`` in the Android app.
    """
    name = _clean_name(name)
    result = copy.deepcopy(items)
    index = _index_of_name(result, name)
    if index is None:
        return [new_item(name), *result]
    entry = result[index]
    if entry.get("strike"):
        entry["strike"] = False
        return result
    if count_up:
        count = _number(entry.get("count"))
        entry["count"] = 2 if count == 0 else _clean_number(count + 1)
        if unit_of(entry) is None:
            entry["counttyp"] = default_unit
    return result


def set_done(items: Items, uid: str, done: bool) -> Items:
    result = copy.deepcopy(items)
    result[_index_of_uid(result, uid)]["strike"] = bool(done)
    return result


def rename(items: Items, uid: str, new_name: str) -> Items:
    new_name = _clean_name(new_name)
    result = copy.deepcopy(items)
    index = _index_of_uid(result, uid)
    other = _index_of_name(result, new_name)
    if other is not None and other != index:
        raise NameExists(new_name)
    result[index]["name"] = new_name
    return result


def update(items: Items, uid: str, *, name: str | None = None, done: bool | None = None) -> Items:
    """Change state and/or name of one item (state first, the uid changes with the name)."""
    result = items
    if done is not None:
        result = set_done(result, uid, done)
    if name is not None and name != next((e.name for e in entries(result) if e.uid == uid), None):
        result = rename(result, uid, name)
    return result if result is not items else copy.deepcopy(items)


def remove(items: Items, uids: list[str] | set[str]) -> Items:
    """Delete items by uid. Uids that are already gone are ignored (someone else deleted them)."""
    wanted = set(uids)
    keep: Items = []
    seen: dict[str, int] = {}
    for entry in items:
        if _type(entry) == ITEM:
            base = _lower(entry.get("name"))
            seen[base] = seen.get(base, 0) + 1
            uid = base if seen[base] == 1 else f"{base}#{seen[base]}"
            if uid in wanted:
                continue
        keep.append(copy.deepcopy(entry))
    return keep


def to_firebase(items: Items) -> Items | None:
    """Value to write. An empty list is stored as ``null``, like the web app does."""
    return items or None


# --- display -------------------------------------------------------------------------------

_COMMA_LANGUAGES = {
    "bg", "cs", "da", "de", "el", "es", "fi", "fr", "hr", "hu", "id", "it", "nb", "nl", "no",
    "pl", "pt", "ro", "ru", "sk", "sl", "sr", "sv", "tr", "uk", "vi",
}
_CURRENCY_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥", "CHF": "CHF", "INR": "₹"}


def _primary(language: str | None) -> str:
    return (language or "en").replace("_", "-").split("-")[0].lower()


def format_number(value: float, language: str | None, decimals: int | None = None) -> str:
    if decimals is None:
        text = str(_clean_number(round(value, 3)))
    else:
        text = f"{value:.{decimals}f}"
    return text.replace(".", ",") if _primary(language) in _COMMA_LANGUAGES else text


def describe(entry: Entry, language: str | None = None, currency: str | None = None) -> str | None:
    """Short description for the to-do item: quantity, price and category, e.g. ``2 kg · 1,99 € · Fruit``."""
    parts: list[str] = []
    if entry.count:
        quantity = format_number(entry.count, language)
        parts.append(f"{quantity} {entry.unit}" if entry.unit else quantity)
    elif entry.unit:
        parts.append(entry.unit)
    if entry.price:
        amount = format_number(entry.price, language, 2)
        symbol = _CURRENCY_SYMBOLS.get((currency or "").upper(), currency or "")
        if not symbol:
            parts.append(amount)
        elif _primary(language) in _COMMA_LANGUAGES:
            parts.append(f"{amount} {symbol}")
        else:
            parts.append(f"{symbol}{amount}")
    if entry.category:
        parts.append(entry.category)
    return " · ".join(parts) or None


Modifier = Callable[[Items], Items]
