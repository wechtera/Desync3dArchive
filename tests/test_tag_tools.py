"""Tag suggestions in best-match order, and the likely-duplicates list with Merge and Not duplicates."""

import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_fix_first import TempCase

from desync_archival import migrations
from desync_archival.api import server
from desync_archival.services import tags
from desync_archival.services.db import get_db_connection
from desync_archival.services.task_manager import TaskManager

COLLECTIONS = 8


class TagCase(TempCase):
    def setUp(self):
        super().setUp()
        with self.conn:
            for collection in range(1, COLLECTIONS + 1):
                self.conn.execute(
                    "INSERT INTO collections (id, name, url, raw_backup_path, source) VALUES (?, ?, '', '', 'mmf')",
                    (collection, f"C{collection}"),
                )

    def tag(self, name, uses=1):
        """A tag on its first `uses` collections. Zero makes the tag with nothing using it."""
        if not uses:
            tags.create(self.conn, name)
        with self.conn:
            for collection in range(1, uses + 1):
                self.conn.execute("INSERT INTO collection_tags (model_id, tag) VALUES (?, ?)", (collection, name))

    def hinted(self, text):
        return [t["name"] for t in tags.hints(self.conn, text)["tags"]]

    def groups(self):
        return [[t["name"] for t in g["tags"]] for g in tags.likely_duplicates(self.conn)["groups"]]

    def client(self):
        app = server.create_app(manage_workers=False)
        app.state.open_database = lambda: get_db_connection(self.db, shared=True)
        return TestClient(app, base_url="http://localhost")


class HintTests(TagCase):
    def setUp(self):
        super().setUp()
        for name, uses in (("dungeon", 2), ("dungeons", 5), ("dungeonsanddragons", 3), ("dungeonos", 1), ("underdungeon", 4)):
            self.tag(name, uses)

    def test_the_exact_tag_then_those_it_starts_then_the_rest_each_most_used_first(self):
        self.assertEqual(self.hinted("dungeon"), ["dungeon", "dungeons", "dungeonsanddragons", "dungeonos", "underdungeon"])

    def test_typed_text_is_read_as_a_tag(self):
        self.assertEqual(self.hinted("  Dungeon ")[0], "dungeon")

    def test_percent_and_underscore_are_letters_not_wildcards(self):
        self.tag("a_b")
        self.tag("axb")
        self.assertEqual(self.hinted("a_b"), ["a_b"])
        self.assertEqual(self.hinted("%"), [])

    def test_a_deleted_tag_isnt_offered(self):
        tags.delete(self.conn, "dungeonos")
        self.assertNotIn("dungeonos", self.hinted("dungeon"))

    def test_nothing_typed_offers_nothing(self):
        self.assertEqual(self.hinted("  "), [])

    def test_up_to_fifty_are_offered_for_the_list_to_scroll(self):
        for number in range(60):
            self.tag(f"x{number:02d}", 0)
        self.assertEqual(len(self.hinted("x")), 50)

    def test_the_route_answers_in_the_same_order(self):
        body = self.client().get("/api/tags?q=dungeon&hints=1").json()
        self.assertEqual([t["name"] for t in body["tags"]][:2], ["dungeon", "dungeons"])
        self.assertEqual(body["tags"][1]["uses"], 5)


class DuplicateTests(TagCase):
    def test_the_same_letters_in_any_spelling(self):
        for name in ("d&d", "dnd", "pre-supported", "presupported", "dungeons&dragons", "dungeonsanddragons"):
            self.tag(name)
        self.assertCountEqual(self.groups(), [
            ["d&d", "dnd"], ["pre-supported", "presupported"], ["dungeons&dragons", "dungeonsanddragons"],
        ])
        reasons = {link["reason"] for g in tags.likely_duplicates(self.conn)["groups"] for link in g["links"]}
        self.assertEqual(reasons, {tags.SAME_LETTERS})

    def test_plurals(self):
        for name in ("base", "bases", "box", "boxes", "ox", "oxs"):
            self.tag(name)
        self.assertCountEqual(self.groups(), [["base", "bases"], ["box", "boxes"]])

    def test_one_letter_off_only_for_longer_words(self):
        for name in ("fantasy", "fantasty", "fantsay", "elf", "elk", "mage", "maze"):
            self.tag(name)
        self.assertEqual(self.groups(), [["fantasty", "fantasy", "fantsay"]])

    def test_a_chain_is_one_group_with_each_pair_saying_why(self):
        self.tag("soldier", 3)
        self.tag("solder", 2)
        self.tag("holder", 1)
        (group,) = tags.likely_duplicates(self.conn)["groups"]
        self.assertEqual([t["name"] for t in group["tags"]], ["soldier", "solder", "holder"])
        pairs = {(link["a"], link["b"]): link["reason"] for link in group["links"]}
        self.assertEqual(pairs, {("solder", "soldier"): tags.ONE_LETTER, ("holder", "solder"): tags.ONE_LETTER})

    def test_groups_come_most_used_first(self):
        self.tag("lord", 1)
        self.tag("lords", 1)
        self.tag("base", 4)
        self.tag("bases", 2)
        self.assertEqual(self.groups(), [["base", "bases"], ["lord", "lords"]])

    def test_a_deleted_tag_is_left_out(self):
        self.tag("base")
        self.tag("bases")
        tags.delete(self.conn, "bases")
        self.assertEqual(self.groups(), [])

    def test_not_duplicates_hides_the_group_until_a_tag_joins(self):
        self.tag("fantasy")
        self.tag("fantasty")
        tags.set_aside(self.conn, ["fantasy", "fantasty"])
        self.assertEqual(self.groups(), [])
        self.assertEqual(tags.likely_duplicates(self.conn)["set_aside"], 1)
        self.tag("fantasys")
        self.assertEqual(self.groups(), [["fantasty", "fantasy", "fantasys"]])

    def test_bring_back_lists_every_group_again(self):
        self.tag("base")
        self.tag("bases")
        tags.set_aside(self.conn, ["base", "bases"])
        self.assertEqual(tags.bring_back(self.conn), {"restored": 1})
        self.assertEqual(self.groups(), [["base", "bases"]])


class MergeTests(TagCase):
    def setUp(self):
        super().setUp()
        self.tag("fantasy", 3)
        self.tag("fantasty", 2)
        self.tag("fanstasy", 1)
        with self.conn:
            self.conn.execute("INSERT INTO collection_tags (model_id, tag) VALUES (5, 'fantasty')")

    def uses(self, name):
        return self.conn.execute("SELECT COUNT(*) FROM collection_tags WHERE tag = ?", (name,)).fetchone()[0]

    def test_every_use_moves_to_the_kept_tag_and_the_old_spellings_are_blocked(self):
        result = tags.merge(self.conn, "fantasy", ["fantasty", "fanstasy"])
        self.assertEqual(result, {"kept": "fantasy", "merged": ["fanstasy", "fantasty"]})
        self.assertEqual((self.uses("fantasy"), self.uses("fantasty"), self.uses("fanstasy")), (4, 0, 0))
        with self.conn:
            self.conn.execute("INSERT INTO collection_tags (model_id, tag) VALUES (6, 'fantasty')")
        self.assertEqual(self.uses("fantasty"), 0, "a later scan can't bring an old spelling back")

    def test_an_unknown_name_changes_nothing(self):
        with self.assertRaisesRegex(tags.TagRefused, "isn't a tag"):
            tags.merge(self.conn, "fantasy", ["fantasty", "nope"])
        self.assertEqual(self.uses("fantasty"), 3)

    def test_nothing_to_merge_is_refused(self):
        with self.assertRaisesRegex(tags.TagRefused, "at least one"):
            tags.merge(self.conn, "fantasy", ["fantasy"])

    def test_it_is_audited(self):
        tags.merge(self.conn, "fantasy", ["fantasty"])
        row = self.conn.execute("SELECT detail FROM audit_log WHERE action = 'tag_merge'").fetchone()
        self.assertEqual(json.loads(row[0])["merged"], ["fantasty"])


class DuplicateRouteTests(TagCase):
    def setUp(self):
        super().setUp()
        self.tag("fantasy", 2)
        self.tag("fantasty", 1)
        self.http = self.client()

    def post(self, body):
        return self.http.post("/api/tags", json=body)

    def test_the_groups_are_listed(self):
        body = self.http.get("/api/tags/duplicates").json()
        self.assertEqual([t["name"] for t in body["groups"][0]["tags"]], ["fantasy", "fantasty"])
        self.assertEqual(body["groups"][0]["links"], [{"a": "fantasty", "b": "fantasy", "reason": tags.ONE_LETTER}])

    def test_merge(self):
        response = self.post({"action": "merge", "name": "fantasy", "names": ["fantasty"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.http.get("/api/tags/duplicates").json()["groups"], [])

    def test_merge_refused_says_why(self):
        response = self.post({"action": "merge", "name": "fantasy", "names": []})
        self.assertEqual(response.status_code, 400)
        self.assertIn("at least one", response.json()["error"])

    def test_not_duplicates_then_bring_back(self):
        self.assertEqual(self.post({"action": "not_duplicates", "names": ["fantasy", "fantasty"]}).status_code, 200)
        self.assertEqual(self.http.get("/api/tags/duplicates").json(), {"groups": [], "set_aside": 1, "merged": []})
        self.assertEqual(self.post({"action": "bring_back_duplicates"}).status_code, 200)
        self.assertEqual(len(self.http.get("/api/tags/duplicates").json()["groups"]), 1)



class MergeMemoryTests(TagCase):
    """A merge is remembered, so a scan that brings a merged spelling back writes the kept tag (0019).
    Before, the spelling was only blocked, and the model got neither."""

    def setUp(self):
        super().setUp()
        self.tag("fantasy", 3)
        self.tag("fantasty", 2)
        tags.merge(self.conn, "fantasy", ["fantasty"])

    def on(self, collection):
        return sorted(r[0] for r in self.conn.execute("SELECT tag FROM collection_tags WHERE model_id = ?", (collection,)))

    def scan(self, collection, name):
        with self.conn:
            self.conn.execute("INSERT INTO collection_tags (model_id, tag) VALUES (?, ?)", (collection, name))

    def test_a_scan_bringing_a_merged_spelling_writes_the_kept_tag(self):
        self.scan(6, "fantasty")
        self.assertEqual(self.on(6), ["fantasy"])

    def test_insert_or_ignore_is_swapped_too(self):
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO collection_tags (model_id, tag) VALUES (6, 'fantasty')")
        self.assertEqual(self.on(6), ["fantasy"])

    def test_an_item_with_the_kept_tag_gets_no_second_copy(self):
        self.scan(1, "fantasty")
        self.assertEqual(self.on(1), ["fantasy"])

    def test_model_tags_are_swapped_too(self):
        with self.conn:
            model = self.conn.execute("INSERT INTO models (name, state) VALUES ('Hero', 'resolved')").lastrowid
            self.conn.execute("INSERT INTO model_tags (model_id, tag) VALUES (?, 'fantasty')", (model,))
        self.assertEqual([r[0] for r in self.conn.execute("SELECT tag FROM model_tags WHERE model_id = ?", (model,))], ["fantasy"])

    def test_a_kept_tag_taken_off_a_collection_stays_off(self):
        with self.conn:
            self.conn.execute("INSERT INTO removed_tags (collection_id, tag) VALUES (7, 'fantasy')")
        self.scan(7, "fantasty")
        self.assertEqual(self.on(7), [])

    def test_merged_into_a_tag_deleted_later_is_dropped(self):
        tags.delete(self.conn, "fantasy")
        self.scan(6, "fantasty")
        self.assertEqual(self.on(6), [])

    def test_a_rename_is_remembered_too(self):
        self.tag("undead")
        tags.rename(self.conn, "undead", "Ghoulish")
        self.scan(6, "undead")
        self.assertEqual(self.on(6), ["ghoulish"])

    def test_a_later_merge_of_the_kept_tag_carries_earlier_spellings_along(self):
        self.tag("fantasy-genre")
        tags.merge(self.conn, "fantasy-genre", ["fantasy"])
        self.assertEqual({m["name"]: m["merged_into"] for m in tags.merged_spellings(self.conn)},
                         {"fantasty": "fantasy-genre", "fantasy": "fantasy-genre"})
        self.scan(6, "fantasty")
        self.assertEqual(self.on(6), ["fantasy-genre"])

    def test_merging_back_into_a_merged_spelling_makes_it_a_tag_again(self):
        self.tag("fantasty-new")
        tags.create(self.conn, "fantasty")
        tags.merge(self.conn, "fantasty", ["fantasy"])
        self.assertEqual([m["name"] for m in tags.merged_spellings(self.conn)], ["fantasy"])
        self.scan(6, "fantasy")
        self.assertEqual(self.on(6), ["fantasty"])

    def test_creating_a_merged_spelling_keeps_it_from_then_on(self):
        tags.create(self.conn, "fantasty")
        self.scan(6, "fantasty")
        self.assertEqual(self.on(6), ["fantasty"])
        self.assertEqual(tags.merged_spellings(self.conn), [])

    def test_unmerge(self):
        self.assertEqual(tags.unmerge(self.conn, "fantasty"), {"tag": "fantasty", "was_merged_into": "fantasy"})
        self.scan(6, "fantasty")
        self.assertEqual(self.on(6), ["fantasty"])
        self.assertEqual(self.on(1), ["fantasy"], "items merged earlier keep the kept tag")
        row = self.conn.execute("SELECT detail FROM audit_log WHERE action = 'tag_unmerge'").fetchone()
        self.assertEqual(json.loads(row[0])["tag"], "fantasty")
        with self.assertRaisesRegex(tags.TagRefused, "isn't a merged spelling"):
            tags.unmerge(self.conn, "fantasty")

    def test_the_sweep_moves_anything_written_around_the_rule(self):
        self.tag("presuported", 2)
        self.tag("presupported", 1)
        with self.conn:
            self.conn.execute("INSERT INTO tag_merges (name, merged_into) VALUES ('presuported', 'presupported')")
        self.assertEqual(tags.apply_merges(self.conn), 2)
        self.assertEqual((self.on(1), self.on(2)), (["fantasy", "presupported"], ["fantasy", "presupported"]))
        self.assertEqual(tags.apply_merges(self.conn), 0)

    def test_the_merged_spellings_are_listed_for_the_tags_page(self):
        body = self.client().get("/api/tags/duplicates").json()
        self.assertEqual([(m["name"], m["merged_into"]) for m in body["merged"]], [("fantasty", "fantasy")])
        self.assertEqual(self.client().post("/api/tags", json={"action": "unmerge", "name": "fantasty"}).status_code, 200)
        self.assertEqual(self.client().get("/api/tags/duplicates").json()["merged"], [])


class IngestionSweepTests(TagCase):
    def test_every_metadata_ingestion_applies_the_merges_and_says_so(self):
        manager = object.__new__(TaskManager)
        manager.db_path = self.db
        logged = []
        summary = {}
        with patch.object(TaskManager, "_append_log", lambda _self, _task, message: logged.append(message)), \
                patch.object(tags, "apply_merges", return_value=3) as applied:
            manager._apply_tag_merges(9, summary)
        applied.assert_called_once()
        self.assertEqual(summary["tag_merges_swapped"], 3)
        self.assertEqual(logged, ["Tag merges applied: 3 merged spellings swapped for their kept tags."])

    def test_the_ingestion_worker_calls_it_before_saving_the_result(self):
        import inspect
        source = inspect.getsource(TaskManager._async_ingest)
        self.assertLess(source.index("self._apply_tag_merges(task_id, summary)"), source.index("self._finalize_task("))


class MigrationSeedTests(TempCase):
    """0019 starts the table from the merges and renames the audit log recorded."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.conn = sqlite3.connect(Path(self.temp.name) / "library.db")
        self.addCleanup(self.conn.close)
        for version, path in migrations.load_migrations():
            if version <= 18:
                migrations._apply_file(self.conn, version, path)
        rows = [
            ("tag_merge", "ok", {"kept": "dnd", "merged": ["d&d"]}),
            ("tag_merge", "ok", {"kept": "pre-supported", "merged": ["presuported", "presupported"]}),
            ("tag_rename", "ok", {"tag": "undead", "new_name": "Ghoulish Ones"}),
            ("tag_merge", "ok", {"kept": "ghoulish-ones", "merged": ["undead-ish"]}),
            ("tag_rename", "ok", {"tag": "ghoulish-ones", "new_name": "ghoul"}),
            ("tag_merge", "failed", {"kept": "x", "merged": ["y"]}),
            ("tag_merge", "ok", '{"kept": "cut", "merged": ["sho'),
        ]
        with self.conn:
            for action, outcome, detail in rows:
                self.conn.execute(
                    "INSERT INTO audit_log (action, dry_run, outcome, detail) VALUES (?, 0, ?, ?)",
                    (action, outcome, detail if isinstance(detail, str) else json.dumps(detail)),
                )
            self.conn.execute("INSERT INTO tags (name, blocked) VALUES ('presupported', 0)")
        migrations._apply_file(self.conn, 19, migrations.load_migrations()[18][1])

    def test_the_audit_log_seeds_the_table_with_chains_followed(self):
        merged = dict(self.conn.execute("SELECT name, merged_into FROM tag_merges"))
        self.assertEqual(merged, {
            "d&d": "dnd", "presuported": "pre-supported", "undead": "ghoul", "undead-ish": "ghoul", "ghoulish-ones": "ghoul",
        })

    def test_a_spelling_that_is_a_tag_again_isnt_merged(self):
        self.assertIsNone(self.conn.execute("SELECT 1 FROM tag_merges WHERE name = 'presupported'").fetchone())
