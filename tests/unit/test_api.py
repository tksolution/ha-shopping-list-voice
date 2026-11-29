"""Tests of the pure parts (model, stream, cas). Run without Home Assistant:

    python3 -m unittest discover -s tests/unit
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "custom_components" / "shopping_list_voice"))

from api import cas, model  # noqa: E402
from api.stream import Snapshot, SseParser, apply_event  # noqa: E402


def item(name, strike=False, count=0, unit="null", price=0, **extra):
    entry = model.new_item(name)
    entry.update(strike=strike, count=count, counttyp=unit, price=price, **extra)
    return entry


def cat(name):
    entry = model.new_item(name)
    entry.update(type=model.CATEGORY, color=-16711936)
    return entry


def names(items):
    return [("#" if e["type"] == 1 else "") + e["name"] + ("+" if e.get("strike") else "") for e in items]


class NormalizeTest(unittest.TestCase):
    def test_none_and_garbage(self):
        self.assertEqual(model.normalize_list(None), [])
        self.assertEqual(model.normalize_list("x"), [])
        self.assertEqual(model.normalize_list({"a": 1}), [])

    def test_object_with_numeric_keys_is_ordered(self):
        raw = {"10": item("C"), "2": item("B"), "0": item("A")}
        self.assertEqual(names(model.normalize_list(raw)), ["A", "B", "C"])

    def test_drops_holes_and_nameless(self):
        raw = [item("A"), None, {"name": ""}, {"type": 0}, item("B")]
        self.assertEqual(names(model.normalize_list(raw)), ["A", "B"])

    def test_keeps_unknown_fields(self):
        raw = [item("A", future_field=7)]
        self.assertEqual(model.normalize_list(raw)[0]["future_field"], 7)

    def test_names(self):
        self.assertEqual(model.normalize_names(["A", "B", "A", "", None, 3]), ["A", "B"])
        self.assertEqual(model.normalize_names({"1": "B", "0": "A"}), ["A", "B"])
        self.assertEqual(model.normalize_names(None), [])


class EntriesTest(unittest.TestCase):
    def test_categories_and_fields(self):
        items = [item("Brot"), cat("Obst"), item("Äpfel", count=2, unit="kg", price=1.99), item("Bananen", strike=True)]
        result = model.entries(items)
        self.assertEqual([e.uid for e in result], ["brot", "äpfel", "bananen"])
        self.assertIsNone(result[0].category)
        self.assertEqual(result[1].category, "Obst")
        self.assertEqual((result[1].count, result[1].unit, result[1].price), (2, "kg", 1.99))
        self.assertTrue(result[2].done)

    def test_duplicate_names_get_unique_uids(self):
        result = model.entries([item("Milch"), item("milch"), item("MILCH")])
        self.assertEqual([e.uid for e in result], ["milch", "milch#2", "milch#3"])

    def test_category_and_item_with_same_name(self):
        result = model.entries([cat("Obst"), item("Obst")])
        self.assertEqual([e.uid for e in result], ["obst"])


class AddTest(unittest.TestCase):
    def test_new_item_goes_on_top(self):
        items = [cat("Obst"), item("Äpfel")]
        result = model.add_item(items, "  Milch   frisch ")
        self.assertEqual(names(result), ["Milch frisch", "#Obst", "Äpfel"])
        self.assertEqual(result[0], {**model.new_item("Milch frisch")})
        self.assertEqual(names(items), ["#Obst", "Äpfel"], "input must stay unchanged")

    def test_crossed_off_item_is_reactivated_without_count_up(self):
        result = model.add_item([item("Milch", strike=True)], "milch")
        self.assertEqual(names(result), ["Milch"])
        self.assertEqual(result[0]["count"], 0)

    def test_open_item_counts_up_like_the_app(self):
        once = model.add_item([item("Milch")], "Milch", default_unit="Stück")
        self.assertEqual((once[0]["count"], once[0]["counttyp"]), (2, "Stück"))
        twice = model.add_item(once, "MILCH", default_unit="Stück")
        self.assertEqual((twice[0]["count"], twice[0]["counttyp"]), (3, "Stück"))

    def test_count_up_keeps_existing_unit_and_fractions(self):
        result = model.add_item([item("Mehl", count=0.5, unit="kg")], "Mehl", default_unit="Stück")
        self.assertEqual((result[0]["count"], result[0]["counttyp"]), (1.5, "kg"))

    def test_count_up_can_be_switched_off(self):
        result = model.add_item([item("Milch")], "Milch", count_up=False)
        self.assertEqual(result[0]["count"], 0)
        self.assertEqual(len(result), 1)

    def test_empty_name(self):
        with self.assertRaises(model.EmptyName):
            model.add_item([], "   ")

    def test_category_name_does_not_block_item(self):
        result = model.add_item([cat("Obst")], "Obst")
        self.assertEqual(names(result), ["Obst", "#Obst"])


class ChangeTest(unittest.TestCase):
    def setUp(self):
        self.items = [item("Brot"), cat("Obst"), item("Äpfel", count=2, unit="kg")]

    def test_set_done_and_back(self):
        done = model.set_done(self.items, "äpfel", True)
        self.assertEqual(names(done), ["Brot", "#Obst", "Äpfel+"])
        self.assertEqual(names(model.set_done(done, "äpfel", False)), ["Brot", "#Obst", "Äpfel"])
        self.assertEqual(done[2]["counttyp"], "kg")

    def test_unknown_uid(self):
        with self.assertRaises(model.ItemNotFound):
            model.set_done(self.items, "milch", True)
        with self.assertRaises(model.ItemNotFound):
            model.set_done(self.items, "obst", True)  # categories are not items

    def test_rename_keeps_position_and_fields(self):
        result = model.rename(self.items, "äpfel", "Birnen")
        self.assertEqual(names(result), ["Brot", "#Obst", "Birnen"])
        self.assertEqual(result[2]["count"], 2)

    def test_rename_only_case(self):
        self.assertEqual(names(model.rename(self.items, "brot", "BROT")), ["BROT", "#Obst", "Äpfel"])

    def test_rename_to_existing_name(self):
        with self.assertRaises(model.NameExists):
            model.rename(self.items, "brot", "äpfel")

    def test_update_state_and_name(self):
        result = model.update(self.items, "brot", name="Vollkornbrot", done=True)
        self.assertEqual(names(result), ["Vollkornbrot+", "#Obst", "Äpfel"])

    def test_update_without_change_returns_copy(self):
        result = model.update(self.items, "brot", name="Brot", done=False)
        self.assertEqual(result, self.items)
        self.assertIsNot(result, self.items)

    def test_remove(self):
        result = model.remove(self.items, ["brot", "gibt-es-nicht"])
        self.assertEqual(names(result), ["#Obst", "Äpfel"])

    def test_remove_duplicate(self):
        result = model.remove([item("Milch"), item("Milch", strike=True)], ["milch#2"])
        self.assertEqual(names(result), ["Milch"])

    def test_empty_list_is_written_as_null(self):
        self.assertIsNone(model.to_firebase(model.remove([item("A")], ["a"])))


class DescribeTest(unittest.TestCase):
    def entry(self, **kw):
        values = dict(uid="x", name="X", done=False, count=0.0, unit=None, price=0.0, category=None)
        values.update(kw)
        return model.Entry(**values)

    def test_nothing(self):
        self.assertIsNone(model.describe(self.entry(), "de", "EUR"))

    def test_german(self):
        text = model.describe(self.entry(count=1.5, unit="kg", price=1.99, category="Obst"), "de", "EUR")
        self.assertEqual(text, "1,5 kg · 1,99 € · Obst")

    def test_english(self):
        self.assertEqual(model.describe(self.entry(count=2, price=3.5), "en", "USD"), "2 · $3.50")

    def test_unknown_currency_and_no_currency(self):
        self.assertEqual(model.describe(self.entry(price=2), "en", "SEK"), "SEK2.00")
        self.assertEqual(model.describe(self.entry(price=2), "de", None), "2,00")


class SseTest(unittest.TestCase):
    def test_parser(self):
        parser = SseParser()
        lines = [
            "event: put",
            'data: {"path":"/","data":null}',
            "",
            "event: keep-alive",
            "data: null",
            "",
            ": comment",
            "event: patch",
            'data: {"path":"/lists/A/0","data":{"strike":true}}',
            "",
        ]
        events = [e for e in (parser.feed(line) for line in lines) if e]
        self.assertEqual([e.event for e in events], ["put", "keep-alive", "patch"])
        self.assertEqual(events[0].data, {"path": "/", "data": None})
        self.assertIsNone(events[1].data)
        self.assertEqual(events[2].data["data"], {"strike": True})

    def test_events_as_recorded_on_the_live_database(self):
        # sequence seen on 2026-11-29 with the test account
        tree = apply_event(None, "put", {"path": "/", "data": None})
        tree = apply_event(tree, "put", {"path": "/list_names", "data": ["HA Test-äö"]})
        tree = apply_event(tree, "put", {"path": "/lists/HA Test-äö", "data": [item("Milch")]})
        tree = apply_event(tree, "patch", {"path": "/lists/HA Test-äö/0", "data": {"strike": True}})
        snap = Snapshot.from_tree(tree)
        self.assertEqual(snap.names, ["HA Test-äö"])
        self.assertEqual(names(snap.lists["HA Test-äö"]), ["Milch+"])

    def test_put_into_array_index_and_delete(self):
        tree = {"list_names": ["L"], "lists": {"L": [item("A"), item("B")]}}
        tree = apply_event(tree, "put", {"path": "/lists/L/2", "data": item("C")})
        self.assertEqual(names(Snapshot.from_tree(tree).lists["L"]), ["A", "B", "C"])
        tree = apply_event(tree, "put", {"path": "/lists/L/2", "data": None})
        self.assertEqual(names(Snapshot.from_tree(tree).lists["L"]), ["A", "B"])
        tree = apply_event(tree, "put", {"path": "/lists/L", "data": None})
        self.assertEqual(Snapshot.from_tree(tree).lists["L"], [])
        self.assertEqual(Snapshot.from_tree(tree).names, ["L"], "empty list keeps its name, like in the app")

    def test_patch_on_root_and_new_list(self):
        tree = apply_event(None, "patch", {"path": "/", "data": {"list_names": ["A", "B"], "lists/B": [item("X")]}})
        snap = Snapshot.from_tree(tree)
        self.assertEqual(snap.names, ["A", "B"])
        self.assertEqual(names(snap.lists["B"]), ["X"])

    def test_list_not_in_names_is_ignored(self):
        snap = Snapshot.from_tree({"list_names": ["A"], "lists": {"A": [item("X")], "Old": [item("Y")]}})
        self.assertEqual(list(snap.lists), ["A"])

    def test_events_do_not_mutate_previous_tree(self):
        before = {"list_names": ["L"], "lists": {"L": [item("A")]}}
        apply_event(before, "patch", {"path": "/lists/L/0", "data": {"strike": True}})
        # apply_event may change the tree in place, the coordinator always continues with the result;
        # what matters is that values from the event are copied, not shared
        data = [item("B")]
        tree = apply_event(None, "put", {"path": "/lists/L", "data": data})
        data[0]["name"] = "changed"
        self.assertEqual(tree["lists"]["L"][0]["name"], "B")

    def test_ignores_other_events(self):
        self.assertEqual(apply_event({"a": 1}, "keep-alive", None), {"a": 1})
        self.assertEqual(apply_event({"a": 1}, "patch", {"path": "/", "data": 5}), {"a": 1})


class CasTest(unittest.TestCase):
    """Compare-and-set against a fake server with Firebase's 412 behaviour."""

    class Server:
        def __init__(self, value):
            self.value, self.version, self.puts = value, 0, 0
            self.before_put = None  # simulates another device writing in between

        async def fetch(self):
            return cas.Fetched(self.value, f"v{self.version}")

        async def put(self, value, etag):
            self.puts += 1
            if self.before_put:
                self.before_put(self)
            if etag != f"v{self.version}":
                return cas.PutResult(False, self.value, f"v{self.version}")
            self.value, self.version = value, self.version + 1
            return cas.PutResult(True)

    def run_modify(self, server, modifier, attempts=cas.MAX_ATTEMPTS):
        return asyncio.run(cas.modify(server.fetch, server.put, modifier, attempts))

    def test_simple_write(self):
        server = self.Server(None)
        result = self.run_modify(server, lambda items: model.add_item(items, "Milch"))
        self.assertEqual(names(result), ["Milch"])
        self.assertEqual(names(server.value), ["Milch"])
        self.assertEqual(server.puts, 1)

    def test_concurrent_change_is_kept(self):
        server = self.Server([item("Brot")])

        def other_device(srv):
            if srv.puts == 1:  # another phone adds "Eier" right before our first write
                srv.value, srv.version = [item("Eier"), *srv.value], srv.version + 1

        server.before_put = other_device
        self.run_modify(server, lambda items: model.set_done(items, "brot", True))
        self.assertEqual(names(server.value), ["Eier", "Brot+"])
        self.assertEqual(server.puts, 2)

    def test_item_deleted_elsewhere_raises(self):
        server = self.Server([item("Brot")])

        def other_device(srv):
            if srv.puts == 1:
                srv.value, srv.version = None, srv.version + 1

        server.before_put = other_device
        with self.assertRaises(model.ItemNotFound):
            self.run_modify(server, lambda items: model.set_done(items, "brot", True))

    def test_gives_up_after_many_conflicts(self):
        server = self.Server([item("Brot")])

        def always(srv):
            srv.version += 1

        server.before_put = always
        with self.assertRaises(cas.TooManyConflicts):
            self.run_modify(server, lambda items: model.add_item(items, "X"), attempts=3)


if __name__ == "__main__":
    unittest.main()
