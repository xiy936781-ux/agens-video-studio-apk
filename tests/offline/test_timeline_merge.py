"""Offline planning, route and real-local FFmpeg tests for timeline merging."""
import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="agnes_timeline_merge_import_"))
_old_data = os.environ.pop("AGNES_DATA_DIR", None)
_old_out = os.environ.pop("AGNES_OUTPUT_DIR", None)
_old_token = os.environ.pop("AGNES_API_TOKEN", None)
os.environ["AGNES_DATA_DIR"] = str(_TMP / "data")
os.environ["AGNES_OUTPUT_DIR"] = str(_TMP / "outputs")
os.environ["AGNES_API_TOKEN"] = "test-web-token"
_server_spec = importlib.util.spec_from_file_location(
    "server_timeline_merge_tests", ROOT / "server.py")
SERVER = importlib.util.module_from_spec(_server_spec)
_server_spec.loader.exec_module(SERVER)
import timeline_model as TM  # noqa: E402
if _old_data is not None:
    os.environ["AGNES_DATA_DIR"] = _old_data
if _old_out is not None:
    os.environ["AGNES_OUTPUT_DIR"] = _old_out
if _old_token is not None:
    os.environ["AGNES_API_TOKEN"] = _old_token

TOKEN = "test-web-token"


def parent_job(jid="lv_merge_001"):
    segments = []
    for i in range(3):
        segments.append({
            "index": i, "video_id": "vid_%d" % i,
            "status": "succeeded", "progress": 100,
            "url": "https://platform-outputs.agnes-ai.space/seg%d.mp4" % i,
            "video_url": None,
        })
    job = {
        "id": jid, "long": True, "segment_seconds": 10,
        "segments": segments, "status": "succeeded", "progress": 100,
        "merge_status": "ready",
    }
    job["edit"] = TM.default_timeline_model(job)
    return job


def edit_with_order(job, order=(2, 1, 0), disabled=(), trims=None):
    trims = trims or {}
    by_index = {c["seg_index"]: dict(c) for c in job["edit"]["clips"]}
    clips = []
    for position, seg_index in enumerate(order):
        c = by_index[seg_index]
        start, end = trims.get(seg_index, (0.0, 10.0))
        c.update({"order": position, "enabled": seg_index not in disabled,
                  "start": start, "end": end, "duration": end-start})
        clips.append(c)
    return {"clips": clips}


class TimelineMergePlanTests(unittest.TestCase):
    def setUp(self):
        self.job = parent_job()

    def test_enabled_clips_follow_timeline_order_and_trim(self):
        self.job["edit"] = edit_with_order(
            self.job, order=(2, 1, 0), disabled=(1,),
            trims={2: (1.25, 8.5), 0: (0.5, 9.0)})
        plan = SERVER.build_timeline_merge_plan(self.job)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([x["seg_index"] for x in plan["items"]], [2, 0])
        self.assertEqual([x["url"] for x in plan["items"]], [
            self.job["segments"][2]["url"], self.job["segments"][0]["url"]])
        self.assertEqual(plan["items"][0]["start"], 1.25)
        self.assertEqual(plan["items"][1]["end"], 9.0)
        self.assertAlmostEqual(plan["total_duration"], 15.75)

    def test_disabled_pending_or_failed_segment_does_not_block(self):
        self.job["segments"][1]["status"] = "failed"
        self.job["edit"] = edit_with_order(self.job, order=(2, 1, 0), disabled=(1,))
        plan = SERVER.build_timeline_merge_plan(self.job)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([x["seg_index"] for x in plan["items"]], [2, 0])

    def test_enabled_pending_segment_blocks(self):
        self.job["segments"][2]["status"] = "processing"
        self.job["edit"] = edit_with_order(self.job, order=(2, 1, 0))
        plan = SERVER.build_timeline_merge_plan(self.job)
        self.assertFalse(plan["ok"])
        self.assertEqual(plan.get("pending_segments"), 1)

    def test_missing_enabled_url_rejected(self):
        self.job["segments"][2]["url"] = None
        self.job["segments"][2]["video_url"] = None
        self.job["edit"] = edit_with_order(self.job, order=(2, 1, 0))
        plan = SERVER.build_timeline_merge_plan(self.job)
        self.assertFalse(plan["ok"])
        self.assertIn("URL", plan["error"])

    def test_no_enabled_clips_rejected(self):
        self.job["edit"] = edit_with_order(self.job, disabled=(0, 1, 2))
        plan = SERVER.build_timeline_merge_plan(self.job)
        self.assertFalse(plan["ok"])

    def test_fingerprint_ignores_rotating_signed_download_url(self):
        self.job["edit"] = edit_with_order(self.job, order=(2, 1, 0), disabled=(1,))
        first = SERVER.build_timeline_merge_plan(self.job)
        refreshed = copy.deepcopy(self.job)
        for seg in refreshed["segments"]:
            seg["url"] = seg["url"] + "?signature=refreshed"
        second = SERVER.build_timeline_merge_plan(refreshed)
        self.assertEqual(first["fingerprint"], second["fingerprint"])

    def test_fingerprint_changes_with_order_or_trim(self):
        self.job["edit"] = edit_with_order(self.job, order=(2, 1, 0), disabled=(1,))
        first = SERVER.build_timeline_merge_plan(self.job)
        reordered = copy.deepcopy(self.job)
        reordered["edit"] = edit_with_order(reordered, order=(0, 1, 2), disabled=(1,))
        second = SERVER.build_timeline_merge_plan(reordered)
        trimmed = copy.deepcopy(self.job)
        trimmed["edit"] = edit_with_order(trimmed, order=(2, 1, 0), disabled=(1,),
                                           trims={2: (1.0, 10.0)})
        third = SERVER.build_timeline_merge_plan(trimmed)
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.assertNotEqual(first["fingerprint"], third["fingerprint"])


class _Handler(SERVER.H):
    def __init__(self, path, body=None, token=TOKEN):
        self.path = path
        self.request_version = "HTTP/1.1"
        self.command = "POST"
        self.client_address = ("127.0.0.1", 0)
        self.wfile = io.BytesIO()
        payload = json.dumps(body if body is not None else {}).encode()
        self.headers = {"Authorization": "Bearer %s" % token,
                        "Content-Length": str(len(payload))}
        self.rfile = io.BytesIO(payload)
        self._status_code = 200

    def send_response(self, code): self._status_code = code
    def send_header(self, key, value): pass
    def end_headers(self): pass

    @property
    def status_code(self): return self._status_code


def call_merge_route(jid="lv_merge_001"):
    handler = _Handler("/api/jobs/%s/merge" % jid)
    handler.do_POST()
    handler.wfile.seek(0)
    return handler.status_code, json.loads(handler.wfile.read().decode() or "{}")


class TimelineMergeRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_timeline_route_"))
        self._patches = [patch.object(SERVER, "DATA", self.tmp / "data"),
                         patch.object(SERVER, "OUT", self.tmp / "out")]
        for p in self._patches: p.start()
        SERVER.OUT.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for p in reversed(self._patches): p.stop()

    def _run_fake_merge(self, job, jobs_load_side_effect=None):
        calls = {"downloads": [], "merge_inputs": [], "saved": []}
        jobs_source = {job["id"]: job}
        def fake_download(url, dest):
            calls["downloads"].append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32)
            return {"ok": True, "error": None}
        def fake_merge(inputs, output):
            calls["merge_inputs"] = copy.deepcopy(inputs)
            output.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 128)
            return {"ok": True, "error": None, "output": str(output)}
        def save(jobs): calls["saved"].append(copy.deepcopy(jobs))
        with patch.object(SERVER, "jobs_load", side_effect=jobs_load_side_effect or
                          (lambda: copy.deepcopy(jobs_source))), \
             patch.object(SERVER, "jobs_save", side_effect=save), \
             patch.object(SERVER, "download_segment_limited", side_effect=fake_download), \
             patch.object(SERVER, "merge_timeline_segments_ffmpeg", side_effect=fake_merge), \
             patch.object(SERVER, "ffmpeg_available", return_value=True), \
             patch.object(SERVER, "ffprobe_available", return_value=True):
            status, body = call_merge_route(job["id"])
        return status, body, calls

    def test_route_downloads_only_enabled_clips_in_order_and_passes_trims(self):
        job = parent_job()
        job["segments"][1]["status"] = "failed"
        job["edit"] = edit_with_order(job, order=(2, 1, 0), disabled=(1,),
                                      trims={2: (1.5, 8.0), 0: (0.25, 9.5)})
        status, body, calls = self._run_fake_merge(job)
        self.assertEqual(status, 200, body)
        self.assertEqual(calls["downloads"], [job["segments"][2]["url"], job["segments"][0]["url"]])
        self.assertEqual([x["start"] for x in calls["merge_inputs"]], [1.5, 0.25])
        self.assertEqual([x["end"] for x in calls["merge_inputs"]], [8.0, 9.5])
        saved = calls["saved"][-1][job["id"]]
        self.assertEqual(saved["merge_status"], "merged")
        self.assertEqual(saved["merged_edit_sha256"], SERVER.build_timeline_merge_plan(job)["fingerprint"])

    def test_route_preserves_job_id_ending_in_merge_rstrip_character(self):
        # UUID-like IDs can end in hex 'e'; rstrip("/merge") used to erase it.
        job = parent_job(jid="lv_task_abcde")
        status, body, calls = self._run_fake_merge(job)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(calls["downloads"]), 3)
        self.assertEqual(calls["saved"][-1]["lv_task_abcde"]["merge_status"], "merged")

    def test_route_reuses_only_matching_edit_fingerprint(self):
        job = parent_job()
        plan = SERVER.build_timeline_merge_plan(job)
        existing = SERVER.OUT / "existing.mp4"
        existing.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64)
        job.update({"merge_status": "merged", "merged_file": str(existing),
                    "merged_edit_sha256": plan["fingerprint"]})
        status, body, calls = self._run_fake_merge(job)
        self.assertEqual(status, 200, body)
        self.assertTrue(body.get("reused"))
        self.assertEqual(calls["downloads"], [])
        self.assertEqual(calls["merge_inputs"], [])

    def test_edit_changed_while_ffmpeg_running_discards_output(self):
        job = parent_job()
        job["edit"] = edit_with_order(job, order=(2, 1, 0))
        changed = copy.deepcopy(job)
        changed["edit"]["clips"][0]["start"] = 1.0
        changed["edit"]["clips"][0]["duration"] = 9.0
        snapshots = [
            {job["id"]: copy.deepcopy(job)},
            {job["id"]: copy.deepcopy(job)},
            {job["id"]: changed},
        ]
        iterator = iter(snapshots)
        status, body, calls = self._run_fake_merge(job, jobs_load_side_effect=lambda: next(iterator))
        self.assertEqual(status, 409, body)
        self.assertIn("时间线", body.get("error", ""))
        self.assertEqual(len(calls["saved"]), 1)
        self.assertEqual(calls["saved"][0][job["id"]]["merge_status"], "merging")
        outputs = list(SERVER.OUT.glob("lv_merge_001_merged_*.mp4"))
        self.assertEqual(outputs, [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "FFmpeg/ffprobe unavailable")
class TimelineMergeRealFFmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agnes_timeline_ffmpeg_"))
        self.red = self.tmp / "red.mp4"
        self.green = self.tmp / "green.mp4"
        self.blue = self.tmp / "blue.mp4"
        self._make_clip(self.red, "red", audio=True)
        self._make_clip(self.green, "green", audio=False)
        self._make_clip(self.blue, "blue", audio=True)

    def _make_clip(self, path, color, audio):
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
               "color=c=%s:s=160x120:r=24:d=2" % color]
        if audio:
            cmd.extend(["-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest"])
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
        if audio: cmd.extend(["-c:a", "aac"])
        cmd.append(str(path))
        subprocess.run(cmd, capture_output=True, check=True, timeout=30)

    def test_trim_reorder_concat_and_silent_audio_fill(self):
        output = self.tmp / "timeline.mp4"
        clips = [
            {"path": str(self.blue), "start": 0.5, "end": 1.5},
            {"path": str(self.green), "start": 0.25, "end": 1.0},
            {"path": str(self.red), "start": 1.0, "end": 1.75},
        ]
        result = SERVER.merge_timeline_segments_ffmpeg(clips, output)
        self.assertTrue(result["ok"], result)
        meta = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_type,width,height", "-of", "json", str(output),
        ], capture_output=True, check=True, timeout=30)
        info = json.loads(meta.stdout)
        duration = float(info["format"]["duration"])
        self.assertGreaterEqual(duration, 2.35)
        self.assertLessEqual(duration, 2.7)
        self.assertTrue(any(x.get("codec_type") == "video" for x in info["streams"]))
        self.assertTrue(any(x.get("codec_type") == "audio" for x in info["streams"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
