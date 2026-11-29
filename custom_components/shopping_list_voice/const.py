"""Constants of the Shopping List – Voice Input integration."""

from __future__ import annotations

import logging

DOMAIN = "shopping_list_voice"
LOGGER = logging.getLogger(__package__)

# Firebase project of the app (Android + web app). The Web API key is public, it is part of every
# page of https://shopping-app.net/lists/. Access to the data is protected by Firebase Auth and the
# database rules (only sync/{uid} of the signed-in account).
# TODO: switch to the integration's own key (restricted to Identity Toolkit + Token Service).
API_KEY = "AIzaSyAhxp6udOeKFzDSnCCz7Covl6SNTeqkFcE"
DATABASE_URL = "https://shopping-app-47e73.firebaseio.com"

CONF_UID = "uid"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_COUNT_UP = "count_up_existing"
DEFAULT_COUNT_UP = True

# Default unit when an existing item is counted up, the app's string "item_edit_typ_default".
DEFAULT_UNITS: dict[str, str] = {
    "ar": "قطعة",
    "bg": "Брой",
    "cs": "Kus",
    "da": "Styk",
    "de": "Stück",
    "el": "Κομμάτι",
    "en": "Piece",
    "es": "Pieza",
    "fi": "Pala",
    "fil": "Piraso",
    "fr": "Pièce",
    "he": "חלק",
    "hi": "पीस",
    "hr": "Komad",
    "hu": "Darab",
    "id": "Bagian",
    "it": "Pezzo",
    "ja": "個",
    "ko": "조각",
    "nb": "Stykke",
    "nl": "Stuk",
    "pl": "szt",
    "pt": "Peça",
    "pt-BR": "Peça",
    "ro": "Bucată",
    "ru": "Кусок",
    "sr": "Deo",
    "sv": "Stycke",
    "th": "ชิ้น",
    "tr": "Parça",
    "uk": "Шматок",
    "ur": "ٹکڑا",
    "vi": "Món đồ",
}


def default_unit(language: str | None) -> str:
    """Unit in the language of Home Assistant, e.g. "Stück" for "de", fallback "Piece"."""
    if not language:
        return DEFAULT_UNITS["en"]
    code = language.replace("_", "-")
    if code in DEFAULT_UNITS:
        return DEFAULT_UNITS[code]
    head, _, region = code.partition("-")
    head = head.lower()
    if region and f"{head}-{region.upper()}" in DEFAULT_UNITS:
        return DEFAULT_UNITS[f"{head}-{region.upper()}"]
    return DEFAULT_UNITS.get({"iw": "he", "in": "id", "no": "nb"}.get(head, head), DEFAULT_UNITS["en"])
