"""MMF refusing downloads holds the queue instead of filing every file (E67), Download Again
queues what Download Issues lists (E69), a ZIP Python can't check is kept (E70), and clearing
jobs says which still have issues (E71). Prompted by 2026-11-19, when a session that stopped
working filed 1,175 issues in 27 minutes."""

import asyncio
import email.utils
import io
import json
import sqlite3
import threading
import time
import zipfile
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from test_download_issues import SECOND_URL, IssueCase, Server, ok
from test_fix_first import FILE_URL, DownloadCase
from test_mmf_requests import REAL_ASYNC_CLIENT

from desync_archival.api import server
from desync_archival.services import mmf_refusals as refusals
from desync_archival.services.db import get_db_connection
from desync_archival.services.downloader import answered_from, queue_models
from desync_archival.services.mmf_refusals import MmfRefused
from desync_archival.services.task_manager import TaskManager

PAGE = b"<!DOCTYPE html><html>Sign in to MyMiniFactory</html>"


def limited(seconds=None):
    headers = {"Retry-After": str(seconds)} if seconds is not None else {}
    return httpx.Response(429, headers=headers)


class RetryAfterTests(IssueCase):
    def test_seconds(self):
        self.assertEqual(refusals.retry_after_seconds("120"), 120.0)

    def test_an_http_date(self):
        now = 1_800_000_000
        header = email.utils.formatdate(now + 300, usegmt=True)
        self.assertEqual(refusals.retry_after_seconds(header, now=now), 300.0)

    def test_a_date_already_past_is_no_wait(self):
        self.assertEqual(refusals.retry_after_seconds(email.utils.formatdate(1_000, usegmt=True)), 0.0)

    def test_absent_or_unreadable_is_none(self):
        for header in (None, "", "soon"):
            self.assertIsNone(refusals.retry_after_seconds(header))

    def test_waits_read_as_people_say_them(self):
        self.assertEqual(refusals.describe_wait(30), "30 seconds")
        self.assertEqual(refusals.describe_wait(900), "15 minutes")
        self.assertEqual(refusals.describe_wait(7200), "2 hours")


class RefusalCase(IssueCase):
    def setUp(self):
        super().setUp()
        self.add_second_file()

    def job(self):
        return self.conn.execute("SELECT status, error_message, retry_count FROM download_jobs WHERE id = 1").fetchone()

    def reason(self):
        row = self.conn.execute("SELECT value FROM app_settings WHERE key = 'circuit_breaker_reason'").fetchone()
        return row[0] if row else ""

    def wait_ends(self):
        self.dm._wait_until = time.time() - 1


class LimitTests(RefusalCase):
    def test_a_429_waits_and_files_nothing(self):
        server = Server({FILE_URL: [limited(120)], SECOND_URL: [ok(self.CONTENT)]})
        self.run_job(server)
        self.assertEqual(self.issues(), [], "MMF refusing isn't a problem with the file")
        self.assertEqual(tuple(self.job()), ("pending", None, 0), "back to waiting, and not counted as a failed try")
        self.assertEqual(server.calls(FILE_URL), 1, "no second try into a refusal")
        self.assertEqual(server.calls(SECOND_URL), 0)
        self.assertAlmostEqual(self.dm.waiting_until() - time.time(), 120, delta=5)
        self.assertFalse(self.dm.is_circuit_breaker_tripped())
        self.assertEqual(self.attempts(), [(9, 1, "held")])

    def test_without_retry_after_it_waits_fifteen_minutes(self):
        self.run_job(Server({FILE_URL: [limited()]}))
        self.assertAlmostEqual(self.dm.waiting_until() - time.time(), 15 * 60, delta=5)

    def test_no_job_is_claimed_during_the_wait(self):
        self.run_job(Server({FILE_URL: [limited(120)]}))
        with patch.object(self.dm, "_claim_next_download_job") as claim, \
                patch("desync_archival.services.downloader.time.sleep"):
            self.dm._download_next(1)
        claim.assert_not_called()

    def test_after_the_wait_the_queue_carries_on_by_itself(self):
        self.run_job(Server({FILE_URL: [limited(120)]}))
        self.wait_ends()
        self.assertFalse(self.dm._held())
        self.run_stage(Server({FILE_URL: [ok(self.CONTENT)], SECOND_URL: [ok(self.CONTENT)]}))
        self.assertEqual(self.job()["status"], "staging_complete")
        self.assertFalse(self.dm._waited_since_good, "a good file starts the count again")

    def test_a_second_refusal_after_the_wait_holds_the_queue(self):
        self.run_job(Server({FILE_URL: [limited(120)]}))
        self.wait_ends()
        self.run_job(Server({FILE_URL: [limited(120)]}))
        self.assertTrue(self.dm.is_circuit_breaker_tripped())
        self.assertIn("again after the queue waited", self.reason())
        self.assertIn("held until you resume", self.reason())
        self.assertEqual(self.job()["status"], "pending")
        self.assertEqual(self.issues(), [])

    def test_a_good_file_between_lets_the_next_429_wait_again(self):
        self.dm._refused(MmfRefused("first", 429, 60))
        self.wait_ends()
        self.dm._good_file()
        self.dm._refused(MmfRefused("second", 429, 60))
        self.assertFalse(self.dm.is_circuit_breaker_tripped())
        self.assertTrue(self.dm.waiting_until())

    def test_a_file_that_lands_during_the_wait_doesnt_count_as_good(self):
        self.dm._refused(MmfRefused("first", 429, 60))
        self.dm._good_file()
        self.wait_ends()
        self.dm._refused(MmfRefused("second", 429, 60))
        self.assertTrue(self.dm.is_circuit_breaker_tripped())

    def test_two_workers_meeting_one_refusal_wait_once(self):
        self.dm._refused(MmfRefused("first", 429, 60))
        self.dm._refused(MmfRefused("second", 429, 300))
        self.assertFalse(self.dm.is_circuit_breaker_tripped())
        self.assertAlmostEqual(self.dm.waiting_until() - time.time(), 300, delta=5, msg="the longer of the two")

    def test_a_wait_longer_than_an_hour_is_the_owners_call(self):
        self.run_job(Server({FILE_URL: [limited(7200)]}))
        self.assertTrue(self.dm.is_circuit_breaker_tripped())
        self.assertIn("wait 2 hours", self.reason())
        self.assertFalse(self.dm.waiting_until())

    def test_a_429_on_the_link_check_waits_too(self):
        self.dm.access_token = "token"
        with self.conn:
            self.conn.execute("UPDATE model_files SET download_url = NULL WHERE file_id = 9")

        def mmf(request):
            return limited(60) if "/api/v2/" in str(request.url) else ok(self.CONTENT)

        self.run_job(mmf)
        self.assertEqual(self.job()["status"], "pending")
        self.assertTrue(self.dm.waiting_until())
        self.assertEqual(self.issues(), [])

    def test_another_worker_stops_before_its_next_file(self):
        def first_file():
            self.dm._refused(MmfRefused("another worker's 429", 429, 60))
            return ok(self.CONTENT)

        server = Server({FILE_URL: [first_file], SECOND_URL: [ok(self.CONTENT)]})
        self.run_job(server)
        self.assertEqual(server.calls(SECOND_URL), 0)
        self.assertEqual(self.job()["status"], "pending")
        self.assertEqual(self.issues(), [])

    def test_a_401_still_fails_the_job_as_before(self):
        self.run_job(Server({FILE_URL: [httpx.Response(401)]}))
        self.assertEqual(self.job()["status"], "failed")
        self.assertTrue(self.dm.is_circuit_breaker_tripped())

    def test_resume_ends_the_wait(self):
        self.dm._refused(MmfRefused("first", 429, 600))
        self.dm.resume()
        self.assertFalse(self.dm.waiting_until())

    def test_resuming_a_hold_starts_the_count_again(self):
        self.dm._refused(MmfRefused("first", 429, 60))
        self.wait_ends()
        self.dm._refused(MmfRefused("second", 429, 60))
        self.dm.reset_circuit_breaker()
        self.dm._refused(MmfRefused("third", 429, 60))
        self.assertFalse(self.dm.is_circuit_breaker_tripped(), "the owner's resume earns one more wait")

    def test_the_status_shows_the_wait_and_why(self):
        self.run_job(Server({FILE_URL: [limited(120)]}))
        status = self.dm.get_status()
        self.assertEqual(status["wait_reason"], "MMF refused a download with HTTP 429 and asked for 2 minutes.")
        self.assertTrue(status["wait_until"].endswith("+00:00"))

    def test_the_status_has_no_wait_once_it_ends(self):
        self.dm._refused(MmfRefused("first", 429, 60))
        self.wait_ends()
        status = self.dm.get_status()
        self.assertEqual((status["wait_until"], status["wait_reason"]), (None, ""))


class PageTests(RefusalCase):
    def test_three_pages_in_a_row_hold_the_queue_for_fresh_cookies(self):
        self.run_job(Server({FILE_URL: [ok(PAGE)], SECOND_URL: [ok(PAGE)]}))
        self.assertTrue(self.dm.is_circuit_breaker_tripped())
        self.assertIn("web page instead of the file 3 times in a row", self.reason())
        self.assertIn("www.myminifactory.com/download/b", self.reason())
        self.assertIn("Paste fresh cookies in Settings", self.reason())
        self.assertEqual(self.issues(), [], "none of these files is at fault")
        self.assertEqual(self.job()["status"], "pending")
        self.assertFalse(self.part().exists())

    def test_one_bad_file_between_good_ones_is_still_its_own_issue(self):
        self.run_stage(Server({FILE_URL: [ok(PAGE)], SECOND_URL: [ok(self.CONTENT)]}))
        self.assertFalse(self.dm.is_circuit_breaker_tripped())
        self.assertEqual([row["file_id"] for row in self.issues()], [9])
        self.assertEqual(self.dm._pages_in_a_row, 0, "the good file starts the count again")

    def test_the_issue_says_where_the_page_came_from(self):
        self.run_stage(Server({FILE_URL: [ok(PAGE)], SECOND_URL: [ok(self.CONTENT)]}))
        self.assertIn("a web page, not the file, from www.myminifactory.com/download/a", self.issues()[0]["detail"])

    def test_a_file_server_is_named_by_its_host_alone(self):
        self.assertEqual(answered_from(httpx.URL("https://dl4.myminifactory.com/f/abc123/a.zip?sig=x")), "dl4.myminifactory.com")
        self.assertEqual(answered_from(httpx.URL("https://www.myminifactory.com/login?next=1")), "www.myminifactory.com/login")


class UncheckableZipTests(DownloadCase):
    def filename(self):
        return "a.zip"

    def setUp(self):
        super().setUp()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("x.stl", b"solid x" * 50)
        data = bytearray(buffer.getvalue())
        # Method 9 is Deflate64, which Python's zipfile can't read: the case Goldvein met.
        data[8:10] = (9).to_bytes(2, "little")
        central = data.find(b"PK\x01\x02")
        data[central + 10:central + 12] = (9).to_bytes(2, "little")
        self.zip_bytes = bytes(data)
        with self.conn:
            self.conn.execute("UPDATE model_files SET size_bytes = ? WHERE file_id = 9", (len(self.zip_bytes),))

    def test_a_zip_python_cant_read_is_kept_with_a_note(self):
        with self.assertLogs("vault", "WARNING"):
            self.stage(lambda request: httpx.Response(200, content=self.zip_bytes))
        self.assertEqual(self.staged().read_bytes(), self.zip_bytes)
        self.assertEqual(self.job_status(), "staging_complete")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM download_issues").fetchone()[0], 0)
        note = self.conn.execute("SELECT status, error_detail FROM download_audit_log WHERE file_id = 9").fetchone()
        self.assertEqual(note["status"], "kept")
        self.assertIn("without a ZIP check", note["error_detail"])

    def test_a_damaged_zip_still_fails(self):
        damaged = bytearray(self.zip_bytes)
        damaged[8:10] = (0).to_bytes(2, "little")
        central = damaged.find(b"PK\x01\x02")
        damaged[central + 10:central + 12] = (0).to_bytes(2, "little")
        damaged[40] ^= 0xFF
        with self.assertLogs("vault", "WARNING"), self.assertRaisesRegex(RuntimeError, "ZIP validation failed"):
            self.stage(lambda request: httpx.Response(200, content=bytes(damaged)))
        self.assertFalse(self.staged().exists())


class DownloadAgainCase(IssueCase):
    """Model 5 has a.stl stored on the NAS and b.stl never downloaded, as the Frostburn bundle did."""

    def setUp(self):
        super().setUp()
        self.add_second_file()
        self.run_stage(Server({FILE_URL: [ok(self.CONTENT)], SECOND_URL: [httpx.Response(500)]}))
        self.dm._process_nas_offload(1, self.claim_offload(), self.vault)
        # Queuing wakes a running manager instead of starting worker threads in the test.
        self.dm.is_running = True

    def download_again(self, model_ids=None):
        return queue_models(self.conn, self.dm, model_ids or [5], missing_only=True)


class DownloadAgainTests(DownloadAgainCase):
    def test_only_the_missing_file_downloads(self):
        self.download_again()
        server = Server({FILE_URL: [ok(self.CONTENT)], SECOND_URL: [ok(self.CONTENT)]})
        self.run_stage(server)
        self.assertEqual(server.calls(FILE_URL), 0, "a stored file isn't fetched again")
        self.assertEqual(server.calls(SECOND_URL), 1)
        self.assertEqual(self.issues(), [])
        self.assertEqual(self.issues(open_only=False)[-1]["resolution"], "downloaded")

    def test_the_stored_file_stays_where_it_is(self):
        self.download_again()
        self.run_stage(Server({SECOND_URL: [ok(self.CONTENT)]}))
        self.dm._process_nas_offload(1, self.claim_offload(), self.vault)
        self.assertEqual(self.row()["storage_tier"], "nas")
        self.assertEqual(self.nas_file().read_bytes(), self.CONTENT)
        self.assertEqual(self.job_status(), "completed")

    def test_the_queue_counts_only_the_missing_files(self):
        self.download_again()
        job = self.conn.execute("SELECT total_files, total_bytes FROM download_jobs WHERE id = 1").fetchone()
        self.assertEqual(tuple(job), (1, 1000))

    def test_a_queue_from_anywhere_else_downloads_the_whole_model(self):
        self.download_again()
        queue_models(self.conn, self.dm, [5])
        server = Server({FILE_URL: [ok(self.CONTENT)], SECOND_URL: [ok(self.CONTENT)]})
        self.run_stage(server)
        self.assertEqual((server.calls(FILE_URL), server.calls(SECOND_URL)), (1, 1))

    def test_the_mark_goes_once_the_files_are_staged(self):
        self.download_again()
        self.run_stage(Server({SECOND_URL: [ok(self.CONTENT)]}))
        self.assertFalse(self.dm._is_missing_only(5))

    def test_a_failed_try_keeps_the_mark_for_retry_failed(self):
        self.download_again()
        with self.assertRaises(RuntimeError):
            self.run_stage(Server({SECOND_URL: [httpx.Response(500)]}))
        self.assertTrue(self.dm._is_missing_only(5))

    def test_a_file_settled_meanwhile_leaves_nothing_to_fetch(self):
        self.download_again()
        with self.conn:
            self.conn.execute("UPDATE download_issues SET resolved_at = CURRENT_TIMESTAMP, resolution = 'uploaded'")
            self.conn.execute("""
                INSERT INTO downloaded_files (file_id, model_id, original_filename, cleaned_filename, local_relative_path,
                                              expected_bytes, actual_bytes, file_extension, storage_tier, vault_path)
                VALUES (10, 5, 'b.stl', 'b.stl', 'x/b.stl', 1000, 1000, '.stl', 'nas', '/v/b.stl')
            """)
        with self.assertRaisesRegex(RuntimeError, "Nothing left to download again"):
            self.run_stage(Server({FILE_URL: [ok(self.CONTENT)]}))


class DownloadAgainNameTests(IssueCase):
    """Two files MMF names a.stl, and the second was never downloaded. Download Again named it a.stl
    too, so the NAS move replaced the first file with it (E72, found in the 1.0.4 review)."""
    SECOND_NAME = "a.stl"
    EXPECTED = "a_10.stl"
    OTHER = b"c" * 1000

    def setUp(self):
        super().setUp()
        with self.conn:
            self.conn.execute("""
                INSERT INTO model_files (file_id, model_id, filename, size_bytes, download_url, source, external_key)
                VALUES (10, 5, ?, 1000, ?, 'mmf', '10')
            """, (self.SECOND_NAME, SECOND_URL))
        self.run_stage(Server({FILE_URL: [ok(self.CONTENT)], SECOND_URL: [httpx.Response(500)]}))
        self.dm._process_nas_offload(1, self.claim_offload(), self.vault)
        self.dm.is_running = True
        queue_models(self.conn, self.dm, [5], missing_only=True)
        self.run_stage(Server({SECOND_URL: [ok(self.OTHER)]}))
        self.dm._process_nas_offload(1, self.claim_offload(), self.vault)

    def test_the_stored_file_keeps_its_bytes(self):
        self.assertEqual(self.nas_file().read_bytes(), self.CONTENT)

    def test_the_missing_file_takes_the_name_a_full_download_gives_it(self):
        self.assertEqual((self.nas_file().parent / self.EXPECTED).read_bytes(), self.OTHER)

    def test_each_file_has_its_own_place(self):
        paths = {row[0] for row in self.conn.execute("SELECT vault_path FROM downloaded_files WHERE model_id = 5")}
        self.assertEqual(len(paths), 2)


class DownloadAgainNameCaseTests(DownloadAgainNameTests):
    """The NAS share treats A.STL and a.stl as one file."""
    SECOND_NAME = "A.STL"
    EXPECTED = "A_10.STL"


class DownloadAgainRouteTests(DownloadAgainCase):
    def setUp(self):
        super().setUp()
        app = server.create_app(manage_workers=False)
        app.state.open_database = lambda: get_db_connection(self.db, shared=True)
        app.state.download_manager = lambda: self.dm
        self.client = TestClient(app, base_url="http://localhost")

    def post(self, body=None):
        return self.client.post("/api/download-issues/download-again", json=body or {})

    def test_everything_listed_goes_into_the_queue(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "success": True, "queued": 1, "already_queued": 0, "files": 1, "listed_bytes": 1000,
        })
        self.assertEqual(self.job_status(), "pending")
        self.assertTrue(self.dm._is_missing_only(5))

    def test_a_second_press_leaves_the_queued_model_alone(self):
        self.post()
        self.assertEqual(self.post().json()["already_queued"], 1)
        self.assertEqual(self.post().json()["queued"], 0)

    def test_one_model_by_its_id(self):
        self.assertEqual(self.post({"model_ids": [5]}).json()["queued"], 1)

    def test_a_model_with_nothing_to_download_is_refused(self):
        response = self.post({"model_ids": [404]})
        self.assertEqual(response.status_code, 409)
        self.assertIn("Nothing here needs downloading again", response.json()["error"])

    def test_ids_must_be_numbers(self):
        self.assertEqual(self.post({"model_ids": ["five"]}).status_code, 400)

    def test_it_is_audited(self):
        self.post()
        row = self.conn.execute("SELECT detail FROM audit_log WHERE action = 'download_issue_download_again'").fetchone()
        self.assertEqual(json.loads(row[0])["model_ids"], [5])

    def test_the_listing_shows_each_issues_job(self):
        self.post()
        items = self.client.get("/api/download-issues").json()["items"]
        self.assertEqual([item["job_status"] for item in items], ["pending"])


class ClearIncompleteTests(IssueCase):
    def setUp(self):
        super().setUp()
        with self.conn:
            self.conn.execute("UPDATE download_jobs SET status = 'failed'")
            self.conn.execute("INSERT INTO download_issues (file_id, model_id, kind, detail) VALUES (9, 5, 'not_downloaded', 'x')")
        app = server.create_app(manage_workers=False)
        app.state.open_database = lambda: get_db_connection(self.db, shared=True)
        app.state.download_manager = lambda: self.dm
        self.client = TestClient(app, base_url="http://localhost")

    def clear(self, **body):
        return self.client.request("DELETE", "/api/downloads/queue", json=body).json()

    def test_the_dry_run_counts_jobs_with_issues(self):
        self.assertEqual(self.clear(purge_incomplete=True)["with_issues"], 1)
        self.assertEqual(self.clear(clear_status="failed")["with_issues"], 1)

    def test_a_settled_issue_isnt_counted(self):
        with self.conn:
            self.conn.execute("UPDATE download_issues SET resolved_at = CURRENT_TIMESTAMP, resolution = 'uploaded'")
        self.assertEqual(self.clear(purge_incomplete=True)["with_issues"], 0)

    def test_the_issues_outlive_the_cleared_job(self):
        self.assertEqual(self.clear(purge_incomplete=True, confirm=True)["with_issues"], 1)
        self.assertEqual(len(self.issues()), 1)


class MetadataLimitTests(DownloadCase):
    """The ingest's 429 waits are shared, and read Retry-After as a date too."""

    def setUp(self):
        super().setUp()
        self.root = self.base
        self.manager = object.__new__(TaskManager)
        self.manager.db_path = self.db
        self.manager.root_dir = self.root
        self.manager._lock = threading.Lock()
        self.manager.active_task_id = None
        self.manager._tasks = {}
        db = sqlite3.connect(self.db)
        with db:
            self.task = db.execute("INSERT INTO pipeline_tasks (task_type, status) VALUES ('metadata_ingest', 'running')").lastrowid
        db.close()
        self.sent = []

    def ingest(self, model_ids, answer):
        def build(**kwargs):
            return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(answer), **kwargs)

        with patch("desync_archival.services.task_manager.httpx.AsyncClient", side_effect=build), \
                patch("desync_archival.services.task_manager.secret_store.load", return_value={"mmf_access_token": "token"}):
            asyncio.run(self.manager._async_ingest(self.task, model_ids, 0, "test", len(model_ids)))

    def found(self, model_id):
        return httpx.Response(200, json={"id": model_id, "name": f"M{model_id}", "files": {"items": []},
                                         "designer": {"name": "M", "username": "m"}})

    def log(self):
        db = sqlite3.connect(self.db)
        try:
            return db.execute("SELECT log_output FROM pipeline_tasks WHERE id = ?", (self.task,)).fetchone()[0] or ""
        finally:
            db.close()

    def test_a_retry_after_date_is_waited_out(self):
        def answer(request):
            self.sent.append(time.time())
            if len(self.sent) == 1:
                return httpx.Response(429, headers={"Retry-After": email.utils.formatdate(time.time() + 3, usegmt=True)})
            return self.found(77)

        self.ingest([77], answer)
        self.assertEqual(len(self.sent), 2)
        self.assertGreaterEqual(self.sent[1] - self.sent[0], 1.8, "the old code retried after one second")
        self.assertIn("Every request waits", self.log())

    def test_every_request_waits_not_just_the_one_refused(self):
        refused_at = []

        def answer(request):
            now = time.time()
            self.sent.append((now, str(request.url)))
            if not refused_at:
                refused_at.append(now)
                return httpx.Response(429, headers={"Retry-After": "2"})
            return self.found(int(str(request.url).rsplit("/", 1)[1]))

        self.ingest([1, 2, 3, 4, 5, 6, 7, 8], answer)
        later = [sent for sent, _ in self.sent if sent > refused_at[0]]
        self.assertGreater(len(later), 1)
        self.assertGreaterEqual(min(later) - refused_at[0], 1.8)
