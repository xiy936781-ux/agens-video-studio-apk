"""Offline tests for explicit retry of definitely rejected video segments."""
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="agnes_retry_import_"))
os.environ["AGNES_DATA_DIR"] = str(TMP / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(TMP / "outputs")
os.environ["AGNES_API_TOKEN"] = "test-web-token"
spec = importlib.util.spec_from_file_location("server_video_retry", ROOT / "server.py")
SERVER = importlib.util.module_from_spec(spec); spec.loader.exec_module(SERVER)


class _Handler(SERVER.H):
    def __init__(self, path, token="test-web-token"):
        self.path = path; self.command = "POST"; self.request_version = "HTTP/1.1"
        self.client_address = ("127.0.0.1", 0); self.wfile = io.BytesIO(); self._status_code = 200
        payload = b"{}"; self.headers = {"Authorization": "Bearer " + token, "Content-Length": str(len(payload))}
        self.rfile = io.BytesIO(payload)
    def send_response(self, code): self._status_code = code
    def send_header(self, key, value): pass
    def end_headers(self): pass


class VideoCreateRetryRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_retry_case_")); self.data = self.tmp / "data"; self.out = self.tmp / "outputs"
        self.data.mkdir(); self.out.mkdir(); SERVER.DATA = self.data; SERVER.OUT = self.out
        self.job = {"id": "lv_retry", "long": True, "status": "failed", "model": "agnes-video-2.5-flash",
                    "prompt": "test story", "total_seconds": 30, "segment_seconds": 10, "num_segments": 3,
                    "merge_status": "pending", "segments": [
                        {"index": 0, "video_id": None, "status": "failed", "create_attempts": 5, "auto_create_attempts": 5, "rate_limit_attempts": 5, "error": "http_error: HTTP 429"},
                        {"index": 1, "video_id": "vid-existing", "status": "queued"},
                        {"index": 2, "video_id": None, "status": "needs_review", "error": "timeout"},
                    ]}
        SERVER.jobs_save({"lv_retry": self.job})

    def route(self, path):
        h = _Handler(path); h.do_POST(); return h._status_code, json.loads(h.wfile.getvalue().decode() or "{}")

    def test_definite_failure_is_requeued_and_counters_reset(self):
        status, body = self.route("/api/jobs/lv_retry/retry/0")
        self.assertEqual(status, 202)
        seg = body["segments"][0]
        self.assertEqual(seg["status"], "pending_creation")
        self.assertEqual(seg["auto_create_attempts"], 0)
        self.assertEqual(seg["rate_limit_attempts"], 0)
        self.assertIsNone(seg["error"])
        self.assertIn("next_create_at", seg)

    def test_existing_video_id_cannot_be_recreated(self):
        status, body = self.route("/api/jobs/lv_retry/retry/1")
        self.assertEqual(status, 409)
        self.assertIn("已有 video_id", body["error"])

    def test_ambiguous_result_cannot_be_retried_automatically_or_manually(self):
        status, body = self.route("/api/jobs/lv_retry/retry/2")
        self.assertEqual(status, 409)
        self.assertIn("需要先核对", body["error"])

    def test_unknown_parent_is_404(self):
        status, _ = self.route("/api/jobs/missing/retry/0")
        self.assertEqual(status, 404)


if __name__ == "__main__": unittest.main(verbosity=2)
