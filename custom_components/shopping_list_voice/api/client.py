"""HTTP layer (aiohttp) for Firebase Auth and the Realtime Database REST API.

Only the account's own subtree ``sync/{uid}`` is read or written, with the user's own ID token.
No admin rights, no server of our own.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import aiohttp

from . import cas
from .exceptions import AccessDenied, CannotConnect, InvalidAuth
from .model import Items, Modifier
from .stream import SseEvent, SseParser

SIGN_IN_URL = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
TOKEN_URL = "https://securetoken.googleapis.com/v1/token"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
# Firebase sends keep-alive about every 30 s; no data for 2 minutes means the connection is dead.
STREAM_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=120)

_AUTH_ERRORS = {
    "EMAIL_NOT_FOUND",
    "INVALID_EMAIL",
    "INVALID_GRANT_TYPE",
    "INVALID_LOGIN_CREDENTIALS",
    "INVALID_PASSWORD",
    "INVALID_REFRESH_TOKEN",
    "MISSING_PASSWORD",
    "MISSING_REFRESH_TOKEN",
    "TOKEN_EXPIRED",
    "USER_DISABLED",
    "USER_NOT_FOUND",
}


@dataclass(frozen=True)
class Login:
    uid: str
    email: str
    refresh_token: str


def _error_code(data: Any) -> str:
    if isinstance(data, dict):
        error = data.get("error")
        message = error.get("message", "") if isinstance(error, dict) else error
        return str(message or "").split(" ")[0].split(":")[0]
    return ""


async def _post_json(session: aiohttp.ClientSession, url: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        async with session.post(url, json=body, timeout=REQUEST_TIMEOUT) as resp:
            status = resp.status
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise CannotConnect(str(err)) from err
    if status == 200 and isinstance(data, dict):
        return data
    code = _error_code(data)
    if code in _AUTH_ERRORS:
        raise InvalidAuth(code)
    raise CannotConnect(f"HTTP {status} {code}".strip())


async def sign_in(session: aiohttp.ClientSession, api_key: str, email: str, password: str) -> Login:
    """Log in once with e-mail and password. Only the refresh token is kept afterwards."""
    data = await _post_json(
        session,
        f"{SIGN_IN_URL}?key={api_key}",
        {"email": email, "password": password, "returnSecureToken": True},
    )
    try:
        return Login(uid=data["localId"], email=data.get("email") or email, refresh_token=data["refreshToken"])
    except KeyError as err:
        raise CannotConnect(f"unexpected answer, missing {err}") from err


class FirebaseAuth:
    """Keeps a valid ID token (valid 1 h) using the refresh token."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        refresh_token: str,
        on_new_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        self._session = session
        self._api_key = api_key
        self._refresh_token = refresh_token
        self._on_new_refresh_token = on_new_refresh_token
        self._id_token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def id_token(self, force_refresh: bool = False) -> str:
        async with self._lock:
            if force_refresh or self._id_token is None or time.monotonic() > self._expires_at - 300:
                data = await _post_json(
                    self._session,
                    f"{TOKEN_URL}?key={self._api_key}",
                    {"grant_type": "refresh_token", "refresh_token": self._refresh_token},
                )
                try:
                    self._id_token = str(data["id_token"])
                    lifetime = int(data.get("expires_in", 3600))
                except (KeyError, TypeError, ValueError) as err:
                    raise CannotConnect(f"unexpected token answer: {err}") from err
                self._expires_at = time.monotonic() + lifetime
                new_refresh = data.get("refresh_token")
                if new_refresh and new_refresh != self._refresh_token:
                    self._refresh_token = new_refresh
                    if self._on_new_refresh_token:
                        self._on_new_refresh_token(new_refresh)
            return self._id_token


_NO_BODY = object()


class SyncClient:
    """Read, stream and write ``sync/{uid}`` of the Android/web database."""

    def __init__(self, session: aiohttp.ClientSession, auth: FirebaseAuth, database_url: str, uid: str) -> None:
        self._session = session
        self.auth = auth
        self._base = f"{database_url.rstrip('/')}/sync/{quote(uid, safe='')}"

    def _url(self, *parts: str) -> str:
        return self._base + "".join("/" + quote(part, safe="") for part in parts) + ".json"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        body: Any = _NO_BODY,
        headers: dict[str, str] | None = None,
        retry_auth: bool = True,
    ) -> tuple[int, Any, dict[str, str]]:
        token = await self.auth.id_token()
        request_headers = dict(headers or {})
        kwargs: dict[str, Any] = {}
        if body is not _NO_BODY:
            kwargs["data"] = json.dumps(body, ensure_ascii=False).encode()
            request_headers["Content-Type"] = "application/json"
        try:
            async with self._session.request(
                method, url, params={"auth": token}, headers=request_headers, timeout=REQUEST_TIMEOUT, **kwargs
            ) as resp:
                status = resp.status
                text = await resp.text()
                response_headers = {k: v for k, v in resp.headers.items()}
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect(str(err)) from err
        if status == 401 and retry_auth:
            await self.auth.id_token(force_refresh=True)
            return await self._request(method, url, body=body, headers=headers, retry_auth=False)
        if status in (401, 403):
            raise AccessDenied(text[:200])
        try:
            value = json.loads(text) if text else None
        except ValueError as err:
            raise CannotConnect(f"invalid JSON (HTTP {status})") from err
        return status, value, response_headers

    async def async_get_tree(self) -> Any:
        status, value, _ = await self._request("GET", self._url())
        if status != 200:
            raise CannotConnect(f"HTTP {status}")
        return value

    async def async_modify_list(self, list_name: str, modifier: Modifier) -> Items:
        url = self._url("lists", list_name)

        async def fetch() -> cas.Fetched:
            status, value, headers = await self._request("GET", url, headers={"X-Firebase-ETag": "true"})
            etag = _header(headers, "ETag")
            if status != 200 or etag is None:
                raise CannotConnect(f"HTTP {status} without ETag")
            return cas.Fetched(value, etag)

        async def put(value: Any, etag: str) -> cas.PutResult:
            status, current, headers = await self._request("PUT", url, body=value, headers={"if-match": etag})
            if status == 200:
                return cas.PutResult(True)
            if status == 412:
                return cas.PutResult(False, current, _header(headers, "ETag"))
            raise CannotConnect(f"HTTP {status}")

        return await cas.modify(fetch, put, modifier)

    async def async_stream(self) -> AsyncIterator[SseEvent]:
        """Yield stream events until the connection ends. Raises on errors."""
        token = await self.auth.id_token()
        parser = SseParser()
        try:
            async with self._session.get(
                self._url(),
                params={"auth": token},
                headers={"Accept": "text/event-stream"},
                timeout=STREAM_TIMEOUT,
            ) as resp:
                if resp.status in (401, 403):
                    raise AccessDenied(f"HTTP {resp.status}")
                if resp.status != 200:
                    raise CannotConnect(f"HTTP {resp.status}")
                buffer = b""
                # read chunks ourselves: the first event carries the whole tree in one line,
                # which can be longer than aiohttp's line limit
                async for chunk in resp.content.iter_any():
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        event = parser.feed(line.decode("utf-8", errors="replace"))
                        if event is not None:
                            yield event
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect(str(err)) from err


def _header(headers: dict[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None
