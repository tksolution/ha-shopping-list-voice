"""Live check against a real sync account (test data only!), standard library only.

Uses the same pure modules as the integration (model, stream, cas) with a small urllib
transport instead of aiohttp. Creates the list "HA-Live-Test", runs all commands, two
concurrent writers and the stream, compares, then removes the list again.

    SYNC_EMAIL=... SYNC_PASSWORD=... python3 tests/live/live_check.py
    python3 tests/live/live_check.py --credentials-file /path/with/EMAIL=..+PASSWORT=..
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "custom_components" / "shopping_list_voice"))

from api import cas, model  # noqa: E402
from api.stream import Snapshot, SseParser, apply_event  # noqa: E402
from const import API_KEY, DATABASE_URL  # noqa: E402

LIST = "HA-Live-Test"


def http(method, url, body=None, headers=None):
    data = None if body is None and method != "PUT" else json.dumps(body).encode()
    req = urllib.request.Request(url, method=method, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def login(email, password):
    status, _, body = http(
        "POST",
        f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}",
        {"email": email, "password": password, "returnSecureToken": True},
    )
    assert status == 200, f"login failed: {status}"
    data = json.loads(body)
    status, _, body = http(
        "POST",
        f"https://securetoken.googleapis.com/v1/token?key={API_KEY}",
        {"grant_type": "refresh_token", "refresh_token": data["refreshToken"]},
    )
    assert status == 200, f"token refresh failed: {status}"
    return data["localId"], json.loads(body)["id_token"]


class Transport:
    def __init__(self, uid, token):
        self.base = f"{DATABASE_URL}/sync/{urllib.parse.quote(uid, safe='')}"
        self.token = token
        self.puts = 0
        self.conflicts = 0

    def url(self, *parts):
        return self.base + "".join("/" + urllib.parse.quote(p, safe="") for p in parts) + f".json?auth={self.token}"

    async def modify(self, modifier):
        url = self.url("lists", LIST)

        async def fetch():
            status, headers, body = await asyncio.to_thread(http, "GET", url, None, {"X-Firebase-ETag": "true"})
            assert status == 200
            return cas.Fetched(json.loads(body), headers["ETag"])

        async def put(value, etag):
            self.puts += 1
            status, headers, body = await asyncio.to_thread(http, "PUT", url, value, {"if-match": etag})
            if status == 200:
                return cas.PutResult(True)
            assert status == 412, status
            self.conflicts += 1
            return cas.PutResult(False, json.loads(body), headers.get("ETag"))

        return await cas.modify(fetch, put, modifier, attempts=50)


class Stream(threading.Thread):
    def __init__(self, transport):
        super().__init__(daemon=True)
        self.transport, self.tree, self.events, self.stop = transport, None, 0, False

    def run(self):
        req = urllib.request.Request(self.transport.url(), headers={"Accept": "text/event-stream"})
        parser = SseParser()
        with urllib.request.urlopen(req, timeout=60) as resp:
            for raw in resp:
                if self.stop:
                    return
                event = parser.feed(raw.decode("utf-8"))
                if event and event.event in ("put", "patch"):
                    self.tree = apply_event(self.tree, event.event, event.data)
                    self.events += 1


def show(items):
    out = []
    for e in items:
        text = ("#" if e["type"] == 1 else "") + e["name"] + ("+" if e.get("strike") else "")
        if e.get("count"):
            text += f"*{e['count']}{'' if e.get('counttyp') in (None, 'null') else e['counttyp']}"
        out.append(text)
    return " ".join(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--credentials-file")
    args = parser.parse_args()
    email, password = os.environ.get("SYNC_EMAIL"), os.environ.get("SYNC_PASSWORD")
    if args.credentials_file:
        values = dict(line.strip().split("=", 1) for line in open(args.credentials_file) if "=" in line)
        email, password = values["EMAIL"], values["PASSWORT"]
    uid, token = login(email, password)
    t = Transport(uid, token)
    results = []

    def check(label, condition, detail=""):
        results.append((label, bool(condition)))
        print(("OK   " if condition else "FAIL ") + label + (f"  [{detail}]" if detail else ""))

    status, _, body = http("GET", t.url("list_names"))
    original_names = json.loads(body) or []
    check("Konto erreichbar, Testliste noch nicht vorhanden", status == 200 and LIST not in original_names, str(original_names))

    stream = Stream(t)
    stream.start()
    time.sleep(1.5)
    http("PUT", t.url("list_names"), [*original_names, LIST])

    async def commands():
        r = await t.modify(lambda i: model.add_item(i, "Milch", default_unit="Stück"))
        check("Hinzufügen: neu oben", show(r) == "Milch", show(r))
        await t.modify(lambda i: [*i, model.new_item("Obst") | {"type": 1}, model.new_item("Äpfel")])
        r = await t.modify(lambda i: model.add_item(i, "Brot", default_unit="Stück"))
        check("Hinzufügen: ohne Kategorie über der Kategorie", show(r) == "Brot Milch #Obst Äpfel", show(r))
        r = await t.modify(lambda i: model.add_item(i, "milch", default_unit="Stück"))
        check("Vorhandener offener Artikel: hochzählen 0 -> 2 Stück", show(r) == "Brot Milch*2Stück #Obst Äpfel", show(r))
        r = await t.modify(lambda i: model.set_done(i, "äpfel", True))
        check("Abhaken in Kategorie", show(r) == "Brot Milch*2Stück #Obst Äpfel+", show(r))
        r = await t.modify(lambda i: model.add_item(i, "ÄPFEL", default_unit="Stück"))
        check("Durchgestrichener Artikel: wieder aktiv, nicht doppelt", show(r) == "Brot Milch*2Stück #Obst Äpfel", show(r))
        r = await t.modify(lambda i: model.update(i, "milch", name="Hafermilch", done=True))
        check("Umbenennen + Abhaken", show(r) == "Brot Hafermilch+*2Stück #Obst Äpfel", show(r))
        r = await t.modify(lambda i: model.remove(i, [e.uid for e in model.entries(i) if e.done]))
        check("Erledigte entfernen", show(r) == "Brot #Obst Äpfel", show(r))

    asyncio.run(commands())

    # two writers at the same time, like HA and a phone adding things simultaneously
    def writer(prefix):
        writer_transport = Transport(uid, token)

        async def run():
            for n in range(12):
                await writer_transport.modify(lambda i, n=n: model.add_item(i, f"{prefix}{n:02d}"))

        asyncio.run(run())
        return writer_transport

    writers = []
    threads = [threading.Thread(target=lambda p=p: writers.append(writer(p))) for p in ("HA-", "Handy-")]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    status, _, body = http("GET", t.url("lists", LIST))
    final = model.normalize_list(json.loads(body))
    expected = {f"{p}{n:02d}".lower() for p in ("HA-", "Handy-") for n in range(12)} | {"brot", "äpfel"}
    got = {e.uid for e in model.entries(final)}
    conflicts = sum(w.conflicts for w in writers)
    check("Gleichzeitig 2 x 12 Artikel: keiner verloren, keiner doppelt", got == expected and len(model.entries(final)) == 26,
          f"{len(got)} Artikel, {conflicts} Konflikte (412) automatisch gelöst")

    time.sleep(2)
    snap = Snapshot.from_tree(stream.tree)
    check("Stream zeigt exakt den Serverstand", snap.lists.get(LIST) == final and LIST in snap.names, f"{stream.events} Ereignisse")

    # clean up: remove the list again, restore names
    stream.stop = True
    http("PUT", t.url("list_names"), original_names or None)
    http("DELETE", t.url("lists", LIST))
    status, _, body = http("GET", t.url("lists", LIST))
    check("Aufgeräumt", json.loads(body) is None)
    failed = [label for label, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} bestanden")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
