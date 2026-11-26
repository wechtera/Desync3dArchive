"""Tag suggestions in best-match order, and the likely-duplicates list with Merge and Not duplicates."""

import json

from fastapi.testclient import TestClient
from test_fix_first import TempCase

from desync_archival.api import server
from desync_archival.services import tags
from desync_archival.services.db import get_db_connection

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
        self.assertEqual(self.http.get("/api/tags/duplicates").json(), {"groups": [], "set_aside": 1})
        self.assertEqual(self.post({"action": "bring_back_duplicates"}).status_code, 200)
        self.assertEqual(len(self.http.get("/api/tags/duplicates").json()["groups"]), 1)
