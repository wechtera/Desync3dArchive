"""E74: every name the app saves opens on Windows, Linux and macOS. E75: the file check, which compares
every stored file with the catalog and changes neither."""

import contextlib
import csv
import hashlib
import io
import json
import sys
import unicodedata
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from test_download_issues import SECOND_URL, UploadCase
from test_fix_first import DownloadCase, TempCase

from desync_archival import dbtool
from desync_archival.services import download_issues, file_check, file_import
from desync_archival.services.paths import (
    distinct_filename,
    name_key,
    safe_name,
    safe_relative_paths,
    sanitize_folder_name,
    sanitize_segment,
)
from desync_archival.services.stash_exporter import StashExporter

NFD = unicodedata.normalize("NFD", "Kámil.stl")
NFC = unicodedata.normalize("NFC", "Kámil.stl")


class SafeNameRuleTests(unittest.TestCase):
    TABLE = (
        ("a:b?.stl", "a_b_.stl"),
        ('"x" <y>|z*.stl', "_x_ _y__z_.stl"),
        ("back\\slash.stl", "back_slash.stl"),
        ("tab\there.stl", "tab_here.stl"),
        ("name. ", "name"),
        ("name...", "name"),
        ("  leading.stl", "leading.stl"),
        ("con.stl", "con_.stl"),
        ("COM1", "COM1_"),
        ("Aux.tar.gz", "Aux_.tar.gz"),
        ("LPT¹.txt", "LPT¹_.txt"),
        ("console.stl", "console.stl"),
        ("...", "unnamed"),
        ("", "unnamed"),
    )
    KEPT = (
        "Hero (Supported) & Co, 'Vol. 2' [32mm].stl",
        "Archvillain Bestiary Vol. XXVΙ.rar",
        "龍の騎士.stl",
        "dragon 🐉.stl",
        ".hidden.stl",
    )

    def test_each_name_windows_refuses_changes(self):
        for name, expected in self.TABLE:
            with self.subTest(name=name):
                self.assertEqual(safe_name(name), expected)

    def test_names_every_system_takes_stay_as_they_are(self):
        for name in self.KEPT:
            with self.subTest(name=name):
                self.assertEqual(safe_name(name), name)

    def test_an_accent_is_always_spelled_composed(self):
        self.assertEqual(safe_name(NFD), NFC)
        self.assertNotEqual(NFD, NFC)

    def test_a_long_name_is_cut_by_bytes_and_keeps_its_extension(self):
        name = safe_name("é" * 300 + ".stl")
        self.assertLessEqual(len(name.encode()), 200)
        self.assertTrue(name.endswith("é.stl"), "no character is cut in half")

    def test_a_dot_inside_a_long_name_isnt_taken_for_an_extension(self):
        name = safe_name("Vol. 2 " + "x" * 300)
        self.assertEqual(len(name.encode()), 200)
        self.assertTrue(name.startswith("Vol. 2 xx"))

    def test_capitals_and_accent_spelling_make_one_name(self):
        self.assertEqual(name_key("A.STL"), name_key("a.stl"))
        self.assertEqual(name_key(NFD), name_key(NFC.upper()))
        self.assertNotEqual(name_key("a.stl"), name_key("b.stl"))

    def test_a_name_beside_one_spelled_the_other_way_gets_the_file_id(self):
        self.assertEqual(distinct_filename(NFC, 7, {name_key(NFD)}), unicodedata.normalize("NFC", "Kámil_7.stl"))

    def test_vault_folders_avoid_device_names_and_stay_short(self):
        self.assertEqual(sanitize_segment("con"), "con_")
        self.assertEqual(sanitize_segment("Con Man"), "Con_Man")
        self.assertEqual(len(sanitize_segment("a" * 300)), 150)

    def test_export_folders_follow_the_rule(self):
        self.assertEqual(sanitize_folder_name("[Maker] Hero: The  King?"), "[Maker] Hero_ The King_")
        self.assertEqual(sanitize_folder_name("nul"), "nul_")


class SafeRelativePathTests(unittest.TestCase):
    def test_a_folder_keeps_one_new_name_for_all_its_files(self):
        self.assertEqual(safe_relative_paths(["A:B/x.stl", "A:B/y.stl"]), ["A_B/x.stl", "A_B/y.stl"])

    def test_folders_that_become_one_stay_apart(self):
        self.assertEqual(safe_relative_paths(["A:B/x.stl", "A_B/x.stl"]), ["A_B/x.stl", "A_B_2/x.stl"])

    def test_folders_differing_only_in_capitals_stay_apart(self):
        self.assertEqual(safe_relative_paths(["Big/x.stl", "big/x.stl"]), ["Big/x.stl", "big_2/x.stl"])

    def test_files_that_become_one_stay_apart(self):
        self.assertEqual(safe_relative_paths(["a:b.stl", "a_b.stl", "A_B.stl"]), ["a_b.stl", "a_b_2.stl", "A_B_3.stl"])

    def test_safe_paths_are_unchanged(self):
        paths = ["Pack/Ghouls/Ghoul_A.stl", "Pack/Ghoul_B.stl", "dragon.stl"]
        self.assertEqual(safe_relative_paths(paths), paths)


class DownloadNameTests(DownloadCase):
    def filename(self):
        return "12_Hero: The King?.stl"

    def stored(self):
        self.stage()
        self.dm._process_nas_offload(1, self.claim_offload(), self.vault)
        return self.vault / "Maker" / "2024-01" / "5_Model" / "files"

    def test_a_name_windows_refuses_is_saved_safely(self):
        folder = self.stored()
        self.assertEqual([path.name for path in folder.iterdir()], ["Hero_ The King_.stl"])
        self.assertEqual((folder / "Hero_ The King_.stl").read_bytes(), self.CONTENT)

    def test_the_catalog_points_at_the_saved_name_and_keeps_mmfs(self):
        folder = self.stored()
        row = self.row()
        self.assertEqual((row["cleaned_filename"], row["original_filename"]), ("Hero_ The King_.stl", "12_Hero: The King?.stl"))
        self.assertEqual(row["vault_path"], str(folder / "Hero_ The King_.stl"))


class DownloadAccentTests(DownloadNameTests):
    def filename(self):
        return NFD

    def test_a_name_windows_refuses_is_saved_safely(self):
        self.assertEqual([path.name for path in self.stored().iterdir()], [NFC])

    def test_the_catalog_points_at_the_saved_name_and_keeps_mmfs(self):
        self.stored()
        self.assertEqual((self.row()["cleaned_filename"], self.row()["original_filename"]), (NFC, NFD))


class UploadBesideCapitalsTests(UploadCase):
    """A.STL stored under its own name, as when MMF adds a.stl to the model later, and a.stl never
    arrived. The upload was named a.stl too, which on the NAS is A.STL, so it was refused as something
    the catalog doesn't know."""
    OTHER = b"c" * 1000

    def setUp(self):
        super().setUp()
        self.folder = self.nas_file().parent
        self.folder.mkdir(parents=True)
        (self.folder / "A.STL").write_bytes(self.OTHER)
        with self.conn:
            self.conn.execute("UPDATE collections SET vault_path = ? WHERE id = 5", (str(self.folder.parent),))
            self.conn.execute("UPDATE download_jobs SET status = 'completed'")
            self.conn.execute("""
                INSERT INTO model_files (file_id, model_id, filename, size_bytes, download_url, source, external_key)
                VALUES (10, 5, 'A.STL', 1000, ?, 'mmf', '10')
            """, (SECOND_URL,))
            self.conn.execute("""
                INSERT INTO downloaded_files
                (file_id, model_id, original_filename, cleaned_filename, local_relative_path, actual_bytes, vault_path, storage_tier)
                VALUES (10, 5, 'A.STL', 'A.STL', 'files/A.STL', 1000, ?, 'nas')
            """, (str(self.folder / "A.STL"),))
            download_issues.record(self.conn, 9, 5, "not_downloaded", 1000, None, "HTTP 500")

    def test_the_upload_gets_its_own_name_and_the_stored_file_keeps_its_bytes(self):
        issue = next(row for row in self.issues() if row["file_id"] == 9)
        self.place(issue["id"])
        self.assertEqual((self.folder / "A.STL").read_bytes(), self.OTHER)
        self.assertEqual((self.folder / "a_9.stl").read_bytes(), self.GOOD)


class UploadUnsafeNameTests(UploadCase):
    def filename(self):
        return "a:b.stl"

    def test_the_upload_is_saved_under_a_safe_name(self):
        issue_id = self.fail_outright()
        self.place(issue_id, name="a:b.stl")
        self.assertEqual([path.name for path in self.nas_file().parent.iterdir()], ["a_b.stl"])


class ImportNameTests(TempCase):
    def setUp(self):
        super().setUp()
        self.vault = self.base / "vault"
        self.vault.mkdir()
        self.incoming = self.base / "incoming"
        self.setting(download_root_path=self.vault)
        allowed = patch("desync_archival.settings.is_allowed", return_value=True)
        allowed.start()
        self.addCleanup(allowed.stop)

    def write(self, rel, body=b"solid"):
        path = self.incoming / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def bring(self):
        file_import.import_paths(self.conn, self.db, file_import.check_paths([str(self.incoming / "Pack")]))
        (folder,) = self.vault.glob("ad-hoc/Pack-*")
        return folder

    def stored(self, folder):
        return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())

    def test_every_part_of_a_path_is_saved_safely(self):
        self.write("Pack/Wyrm: Red/arm?.stl", b"a")
        self.write("Pack/Wyrm: Red/leg.stl", b"l")
        self.write("Pack/CON.stl", b"c")
        self.assertEqual(self.stored(self.bring()), ["CON_.stl", "Wyrm_ Red/arm_.stl", "Wyrm_ Red/leg.stl"])

    def test_the_catalog_points_at_the_saved_names_and_keeps_the_sources(self):
        self.write("Pack/Wyrm: Red/arm?.stl", b"a")
        self.bring()
        row = self.conn.execute("SELECT original_filename, cleaned_filename, vault_path FROM downloaded_files").fetchone()
        self.assertEqual((row["original_filename"], row["cleaned_filename"]), ("arm?.stl", "arm_.stl"))
        self.assertTrue(Path(row["vault_path"]).is_file())
        self.assertEqual(self.conn.execute("SELECT filename FROM model_files").fetchone()[0], "arm_.stl")

    def test_a_decomposed_accent_is_saved_composed(self):
        self.write(f"Pack/{NFD}")
        self.assertEqual(self.stored(self.bring()), [NFC])

    def test_two_names_that_become_one_both_survive(self):
        self.write("Pack/a:b.stl", b"1")
        self.write("Pack/a_b.stl", b"2")
        folder = self.bring()
        self.assertEqual(((folder / "a_b.stl").read_bytes(), (folder / "a_b_2.stl").read_bytes()), (b"1", b"2"))


class StashExportNameTests(TempCase):
    def exporter(self):
        (self.base / "work").mkdir(exist_ok=True)
        return StashExporter(db_path=self.db, export_root=self.base / "queue", work_path=self.base / "work",
                             previews_root=self.base / "previews")

    def zipped(self, members):
        archive = self.base / "pack.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            for path, data in members.items():
                handle.writestr(path, data)
        return archive

    def test_a_zip_member_windows_refuses_is_exported_safely(self):
        dest, scratch = self.base / "dest", self.base / "scratch"
        scratch.mkdir()
        names, _ = self.exporter()._unpack_archive_to_dest(self.zipped({"Minis/Hero: Head?.stl": b"h"}), dest, scratch, "all")
        self.assertEqual((names, [path.name for path in dest.iterdir()]), (["Hero_ Head_.stl"], ["Hero_ Head_.stl"]))

    def test_a_rar_member_windows_refuses_is_exported_safely(self):
        def fake_extract_all(_extension, _archive, dest, _unrar, _seven_zip):
            (dest / "Arm|L.stl").write_bytes(b"a")

        dest, scratch = self.base / "dest", self.base / "scratch"
        scratch.mkdir()
        with patch("desync_archival.external.extract_all", side_effect=fake_extract_all):
            self.exporter()._unpack_archive_to_dest(Path("a.rar"), dest, scratch, "all")
        self.assertEqual([path.name for path in dest.iterdir()], ["Arm_L.stl"])

    def test_submodel_members_that_become_one_name_both_survive(self):
        members = {"Minis/a:b.stl": b"1", "Minis/a_b.stl": b"2"}
        vault = self.base / "vault"
        vault.mkdir()
        archive = self.zipped(members).rename(vault / "pack.zip")
        with self.conn:
            self.conn.execute("""
                INSERT INTO collections (id, name, url, raw_backup_path, designer_name, vault_path)
                VALUES (100, 'Squad', '', '', 'Maker', ?)
            """, (str(vault),))
            self.conn.execute("""
                INSERT INTO downloaded_files
                (file_id, model_id, original_filename, cleaned_filename, local_relative_path, actual_bytes, vault_path, storage_tier)
                VALUES (500, 100, 'pack.zip', 'pack.zip', 'pack.zip', 1, ?, 'nas')
            """, (str(archive),))
            self.conn.execute("INSERT INTO file_archive_submodels (id, file_id, model_id, name) VALUES (201, 500, 100, 'Head')")
            for path, data in members.items():
                self.conn.execute("""
                    INSERT INTO file_archive_members (submodel_id, file_id, internal_path, filename, size_bytes)
                    VALUES (201, 500, ?, ?, ?)
                """, (path, Path(path).name, len(data)))
            self.conn.execute("INSERT INTO stashes (id, name) VALUES (1, 'Batch')")
            self.conn.execute("INSERT INTO stash_items (stash_id, item_type, model_id, submodel_id) VALUES (1, 'submodel', 100, 201)")
        result = self.exporter().export_stash(stash_id=1, conn=self.conn)
        folder = Path(result["export_path"]) / "[Maker] Squad" / "Head"
        self.assertEqual(((folder / "a_b.stl").read_bytes(), (folder / "a_b_2.stl").read_bytes()), (b"1", b"2"))


class FileCheckCase(TempCase):
    def setUp(self):
        super().setUp()
        self.vault = self.base / "vault"
        self.files = self.vault / "Maker" / "2024-01" / "5_Model" / "files"
        self.files.mkdir(parents=True)
        self.library = self.base / "library"
        (self.library / "Pack").mkdir(parents=True)
        self.setting(download_root_path=self.vault)
        with self.conn:
            self.conn.execute("INSERT INTO collections (id, name, url, raw_backup_path, source) VALUES (5, 'Model', '', '', 'mmf')")
            self.conn.execute("INSERT INTO external_libraries (id, name, path) VALUES (1, 'Library', ?)", (str(self.library),))
            self.conn.execute(
                "INSERT INTO collections (id, name, url, raw_backup_path, source, library_id) VALUES (6, 'Pack', '', '', 'external', 1)",
            )
        self.next_id = 1

    def stored(self, folder, name, body=b"solid", model_id=5, size=None, cleaned=None, on_disk=True):
        path = folder / name
        if on_disk:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        file_id, self.next_id = self.next_id, self.next_id + 1
        with self.conn:
            self.conn.execute("""
                INSERT INTO downloaded_files
                (file_id, model_id, original_filename, cleaned_filename, local_relative_path, actual_bytes, vault_path, storage_tier)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'nas')
            """, (file_id, model_id, name, cleaned or name, f"files/{name}", len(body) if size is None else size, str(path)))
        return path

    def check(self, **kwargs):
        self.result = file_check.check(self.db, **kwargs)
        return self.result["summary"]["problems"]

    def finding(self, problem):
        (found,) = [f for f in self.result["findings"] if f["problem"] == problem]
        return found


class FileCheckTests(FileCheckCase):
    def test_a_healthy_vault_has_no_problems(self):
        self.stored(self.files, "a.stl")
        self.stored(self.library / "Pack", "b.stl", model_id=6)
        self.assertEqual(self.check(), {})
        self.assertEqual((self.result["summary"]["checked"], self.result["summary"]["ok"]), (2, 2))

    def test_a_missing_file(self):
        self.stored(self.files, "a.stl", on_disk=False)
        self.assertEqual(self.check(), {"file_missing": 1})

    def test_a_name_differing_in_capitals_is_found_although_a_mac_would_open_it(self):
        self.stored(self.files, "a.stl")
        with self.conn:
            self.conn.execute("UPDATE downloaded_files SET cleaned_filename = 'A.stl', vault_path = ?", (str(self.files / "A.stl"),))
        self.assertEqual(self.check(), {"name_differs": 1})
        self.assertIn("differs in capitals", self.finding("name_differs")["detail"])

    def test_a_name_differing_in_accent_spelling(self):
        self.stored(self.files, NFD)
        with self.conn:
            self.conn.execute("UPDATE downloaded_files SET cleaned_filename = ?, vault_path = ?", (NFC, str(self.files / NFC)))
        self.assertEqual(self.check(), {"name_differs": 1})
        detail = self.finding("name_differs")["detail"]
        self.assertIn("differs in accent spelling", detail)
        self.assertIn("\\u0301", detail, "the two spellings are told apart in the report")

    def test_a_size_that_isnt_the_stored_size(self):
        self.stored(self.files, "a.stl", size=999)
        self.assertEqual(self.check(), {"size_differs": 1})
        self.assertIn("5 bytes on disk, 999 in the catalog", self.finding("size_differs")["detail"])

    def test_a_missing_folder_is_one_finding(self):
        self.stored(self.vault / "gone", "a.stl", on_disk=False)
        self.stored(self.vault / "gone", "b.stl", on_disk=False)
        self.assertEqual(self.check(), {"folder_missing": 1})

    def test_a_folder_where_a_file_should_be(self):
        path = self.stored(self.files, "a.stl", on_disk=False)
        path.mkdir()
        self.assertEqual(self.check(), {"not_a_file": 1})

    def test_a_vault_file_the_catalog_doesnt_know(self):
        self.stored(self.files, "a.stl")
        for name in ("stray.stl", ".DS_Store", "._a.stl"):
            (self.files / name).write_bytes(b"x")
        self.assertEqual(self.check(), {"untracked": 1})
        self.assertTrue(self.finding("untracked")["path"].endswith("/stray.stl"))

    def test_a_librarys_own_files_and_names_are_left_alone(self):
        self.stored(self.library / " Busts ", "a.stl", model_id=6)
        (self.library / " Busts " / "readme.txt").write_bytes(b"x")
        self.assertEqual(self.check(), {})

    def test_a_vault_name_breaking_the_rule(self):
        self.stored(self.files, "a:b.stl")
        self.assertEqual(self.check(), {"unsafe_name": 1})
        self.assertEqual(self.finding("unsafe_name")["detail"], "a:b.stl would be a_b.stl")

    def test_the_vault_roots_own_name_is_the_owners_choice(self):
        self.vault = self.base / "My Vault: 2"
        self.setting(download_root_path=self.vault)
        self.stored(self.vault / "Maker", "a.stl")
        self.assertEqual(self.check(), {})

    def test_records_that_disagree(self):
        self.stored(self.files, "a.stl", cleaned="b.stl")
        self.assertEqual(self.check(), {"catalog_disagrees": 1})

    def test_two_records_for_one_file(self):
        self.stored(self.files, "a.stl")
        self.stored(self.files, "a.stl")
        self.assertEqual(self.check(), {"same_file_twice": 1})

    def test_an_offline_library_is_skipped_not_missing(self):
        self.stored(self.library / "Pack", "b.stl", model_id=6)
        self.library.rename(self.base / "unplugged")
        self.assertEqual(self.check(), {})
        self.assertEqual(self.result["summary"]["skipped_offline"], 1)
        self.assertEqual(self.result["offline_roots"], [str(self.library)])

    def test_an_offline_vault_is_skipped_not_missing(self):
        self.stored(self.files, "a.stl")
        self.vault.rename(self.base / "unplugged")
        self.assertEqual(self.check(), {})
        self.assertEqual(self.result["summary"]["skipped_offline"], 1)

    def test_libraries_can_be_left_out(self):
        self.stored(self.files, "a.stl")
        self.stored(self.library / "Pack", "gone.stl", model_id=6, on_disk=False)
        self.assertEqual(self.check(include_library=False), {})
        self.assertEqual(self.result["summary"]["stored_files"], 1)

    def test_a_file_that_lands_while_the_check_runs_isnt_reported(self):
        path = self.stored(self.files, "a.stl", on_disk=False)
        self.check(progress=lambda _done, _total: path.write_bytes(b"solid"))
        self.assertEqual(self.result["summary"]["problems"], {})

    def test_the_catalog_is_never_written(self):
        self.stored(self.files, "a.stl", on_disk=False)
        self.conn.close()
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.check()
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)

    def test_no_catalog_is_refused(self):
        with self.assertRaises(file_check.CheckRefused):
            file_check.check(self.base / "nothing.db")


class FileCheckReportTests(FileCheckCase):
    def setUp(self):
        super().setUp()
        self.stored(self.files, "a.stl", on_disk=False)
        self.stored(self.files, NFC)
        self.out = self.base / "out"

    def test_the_report_is_written_as_json_and_csv(self):
        self.check()
        json_path, csv_path = file_check.write_report(self.result, self.out)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["problems"], {"file_missing": 1})
        self.assertIn("file_missing", report["problem_meanings"])
        self.assertTrue(csv_path.read_bytes().startswith(b"\xef\xbb\xbf"), "Excel reads the accents right")
        rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
        self.assertEqual([(row["problem"], row["file_id"]) for row in rows], [("file_missing", "1")])

    def test_dbtool_runs_it_and_says_where_the_report_is(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["dbtool", "check-files", "--out", str(self.out)]), \
                patch("desync_archival.settings.db_path", return_value=self.db), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(dbtool.main(), 0)
        text = out.getvalue()
        self.assertIn("checked 2 of 2 stored files", text)
        self.assertIn("file_missing: 1", text)
        self.assertEqual(len(list(self.out.glob("file-check-*.json"))), 1)
        self.assertIn("listed 1 of 1 folders", err.getvalue())

    def test_dbtool_refuses_without_a_catalog(self):
        err = io.StringIO()
        with patch.object(sys, "argv", ["dbtool", "check-files", "--out", str(self.out)]), \
                patch("desync_archival.settings.db_path", return_value=self.base / "nothing.db"), \
                contextlib.redirect_stderr(err):
            self.assertEqual(dbtool.main(), 1)
        self.assertIn("No catalog at", err.getvalue())
