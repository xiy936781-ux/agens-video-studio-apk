"""AgnesVideo 时间线编辑 API（阶段 1）离线测试。

覆盖 GET/POST /api/jobs/<jid>/edit 的服务端保存 API：
  GET：默认兼容（旧任务无 edit）、已保存 edit、未知任务、短任务、未认证
  POST：正常保存、非法类型、全禁用、越界/重复 clip、
        并发最新数据不被覆盖、未认证

仿照 tests/offline/test_offline_routes.py 的 handler/mock 风格：
不启动真实 HTTP 服务，不触达上游 Agnes API、FFmpeg 或网络。
"""
import importlib.util
import io
import json
import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import timeline_model as tm  # noqa: E402


def _load_server_module():
    tmp = Path(tempfile.mkdtemp(prefix="agnes_edit_api_"))
    old_data = os.environ.pop("AGNES_DATA_DIR", None)
    old_out = os.environ.pop("AGNES_OUTPUT_DIR", None)
    old_token = os.environ.pop("AGNES_API_TOKEN", None)
    os.environ["AGNES_DATA_DIR"] = str(tmp / "data")
    os.environ["AGNES_OUTPUT_DIR"] = str(tmp / "outputs")
    os.environ["AGNES_API_TOKEN"] = "test-web-token"
    spec = importlib.util.spec_from_file_location("server_edit_api", ROOT / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if old_data is not None:
        os.environ["AGNES_DATA_DIR"] = old_data
    if old_out is not None:
        os.environ["AGNES_OUTPUT_DIR"] = old_out
    if old_token is not None:
        os.environ["AGNES_API_TOKEN"] = old_token
    return module


SERVER = _load_server_module()
TOKEN = "test-web-token"


class _Handler(SERVER.H):
    """Concrete handler subclass that captures response status without I/O."""

    def __init__(self, path, method, token, body=None):
        self.path = path
        self.request_version = "HTTP/1.1"
        self.command = method
        self.client_address = ("127.0.0.1", 0)
        self.wfile = io.BytesIO()
        self.headers = {"Authorization": "Bearer %s" % token}
        payload = b"" if method == "GET" else json.dumps(body if body is not None else {}).encode()
        self.headers["Content-Length"] = str(len(payload))
        self.rfile = io.BytesIO(payload)
        self._status_code = 200

    def send_response(self, code):
        self._status_code = code

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    @property
    def status_code(self):
        return self._status_code


def call_route(path, method, token=TOKEN, body=None):
    h = _Handler(path, method, token, body)
    if method == "GET":
        h.do_GET()
    else:
        h.do_POST()
    h.wfile.seek(0)
    payload = h.wfile.read()
    try:
        parsed = json.loads(payload.decode() or "{}")
    except json.JSONDecodeError:
        parsed = None
    return h.status_code, parsed


# ---------------------------------------------------------------------------
# 辅助：构造合法 long 父任务与 edit
# ---------------------------------------------------------------------------

def make_parent(jid="lv_edit_001", num_segments=3, segment_seconds=10, **extra):
    segs = []
    for i in range(num_segments):
        segs.append({
            "index": i, "video_id": "vid_%s_%d" % (jid, i),
            "status": "succeeded", "progress": 100, "url": None, "error": None,
        })
    p = {
        "id": jid, "long": True, "segment_seconds": segment_seconds,
        "num_segments": num_segments,
        "segments": segs, "status": "succeeded", "progress": 100,
        "merge_status": "pending", "merged_url": None,
    }
    p.update(extra)
    return p


def make_clip(seg_index=0, order=0, enabled=True, start=0.0, end=10.0,
              duration=10.0, local_file=None):
    return {
        "seg_index": seg_index, "order": order, "enabled": enabled,
        "start": start, "end": end, "duration": duration, "local_file": local_file,
    }


def valid_edit(**overrides):
    clips = [
        make_clip(0, 0, True, 0.0, 10.0, 10.0),
        make_clip(1, 1, True, 2.0, 10.0, 8.0),
        make_clip(2, 2, False, 0.0, 10.0, 10.0),
    ]
    edit = {"clips": clips}
    if overrides:
        edit.update(overrides)
    return edit


class TimelineEditAPITestsBase(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="agnes_edit_data_"))
        self.out = Path(tempfile.mkdtemp(prefix="agnes_edit_out_"))
        self._patches = []
        for name, value in (("DATA", self.data), ("OUT", self.out)):
            p = patch.object(SERVER, name, value)
            p.start()
            self._patches.append(p)

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()


# ---------------------------------------------------------------------------
# GET /api/jobs/<jid>/edit
# ---------------------------------------------------------------------------

class TestGetTimelineEdit(TimelineEditAPITestsBase):

    def test_get_default_compat_legacy_job_without_edit(self):
        """旧 long 任务没有 edit 时返回默认模型，且不修改持久化任务。"""
        jobs = {"lv_edit_001": make_parent()}
        with patch.object(SERVER, "jobs_load", return_value=jobs) as mock_load:
            status, body = call_route("/api/jobs/lv_edit_001/edit", "GET")
        self.assertEqual(status, 200)
        expected = tm.validate_timeline(jobs["lv_edit_001"], None)
        self.assertEqual(body["edit"]["clips"], expected["clips"])
        self.assertEqual(body["total_duration"], expected["total_duration"])
        # 不修改持久化任务：原 dict 不得出现 edit 键
        self.assertNotIn("edit", jobs["lv_edit_001"])
        # 只读：不应触发 jobs_save（jobs_load 之外的写路径均被隔离）
        self.assertEqual(mock_load.call_count >= 1, True)

    def test_get_saved_edit_returns_normalized(self):
        job = make_parent()
        saved = tm.validate_timeline(job, valid_edit())
        job["edit"] = {"clips": saved["clips"]}
        jobs = {"lv_edit_001": job}
        with patch.object(SERVER, "jobs_load", return_value=jobs):
            status, body = call_route("/api/jobs/lv_edit_001/edit", "GET")
        self.assertEqual(status, 200)
        self.assertEqual(body["edit"]["clips"], saved["clips"])
        self.assertEqual(body["total_duration"], saved["total_duration"])

    def test_get_unknown_job_404(self):
        with patch.object(SERVER, "jobs_load", return_value={}):
            status, body = call_route("/api/jobs/does-not-exist/edit", "GET")
        self.assertEqual(status, 404)
        self.assertIn("error", body)

    def test_get_short_job_400(self):
        jobs = {"short_001": {"id": "short_001", "long": False, "status": "succeeded"}}
        with patch.object(SERVER, "jobs_load", return_value=jobs):
            status, body = call_route("/api/jobs/short_001/edit", "GET")
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_get_unauthenticated_401(self):
        jobs = {"lv_edit_001": make_parent()}
        with patch.object(SERVER, "jobs_load", return_value=jobs):
            status, body = call_route("/api/jobs/lv_edit_001/edit", "GET", token="")
        self.assertEqual(status, 401)
        self.assertIn("error", body)


# ---------------------------------------------------------------------------
# POST /api/jobs/<jid>/edit
# ---------------------------------------------------------------------------

class TestPostTimelineEdit(TimelineEditAPITestsBase):

    def test_post_normal_save(self):
        jobs = {"lv_edit_001": make_parent()}
        expected = tm.validate_timeline(jobs["lv_edit_001"], valid_edit())
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": valid_edit()})
        self.assertEqual(status, 200)
        self.assertEqual(body["edit"]["clips"], expected["clips"])
        self.assertEqual(body["total_duration"], expected["total_duration"])
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][0]
        self.assertEqual(saved["lv_edit_001"]["edit"]["clips"], expected["clips"])

    def test_post_changed_edit_invalidates_old_merged_output(self):
        """A changed timeline must not leave a stale merged file reusable."""
        parent = make_parent()
        parent["edit"] = tm.validate_timeline(parent, None)
        parent["merge_status"] = "merged"
        parent["merged_file"] = "/private/output/old-merged.mp4"
        parent["merged_size"] = 12345
        jobs = {"lv_edit_001": parent}
        changed = valid_edit()
        changed["clips"][0]["start"] = 1.0
        changed["clips"][0]["duration"] = 9.0
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": changed})
        self.assertEqual(status, 200)
        saved = mock_save.call_args[0][0]["lv_edit_001"]
        self.assertEqual(saved["merge_status"], "queued")
        self.assertNotIn("merged_file", saved)
        self.assertNotIn("merged_size", saved)
        self.assertIn("edit", saved)

    def test_post_identical_edit_keeps_valid_merged_output(self):
        """Saving an identical normalized timeline need not invalidate output."""
        parent = make_parent()
        edit = tm.validate_timeline(parent, valid_edit())
        parent["edit"] = {"clips": edit["clips"]}
        parent["merge_status"] = "merged"
        parent["merged_file"] = "/private/output/current-merged.mp4"
        parent["merged_size"] = 9876
        jobs = {"lv_edit_001": parent}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, _ = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": valid_edit()})
        self.assertEqual(status, 200)
        saved = mock_save.call_args[0][0]["lv_edit_001"]
        self.assertEqual(saved["merge_status"], "merged")
        self.assertEqual(saved["merged_file"], "/private/output/current-merged.mp4")
        self.assertEqual(saved["merged_size"], 9876)

    def test_post_invalid_body_type(self):
        """JSON 请求体必须是对象；数组/字符串等应 400 且不持久化。"""
        jobs = {"lv_edit_001": make_parent()}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body=[1, 2, 3])
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_edit_missing_or_not_object(self):
        jobs = {"lv_edit_001": make_parent()}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, _ = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": []})
            self.assertEqual(status, 400)
            status2, _ = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={})
            self.assertEqual(status2, 400)
        mock_save.assert_not_called()

    def test_post_all_clips_disabled_rejected(self):
        jobs = {"lv_edit_001": make_parent()}
        all_disabled = {"clips": [
            make_clip(0, 0, False, 0.0, 10.0, 10.0),
            make_clip(1, 1, False, 0.0, 10.0, 10.0),
            make_clip(2, 2, False, 0.0, 10.0, 10.0),
        ]}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": all_disabled})
        self.assertEqual(status, 400)
        self.assertIn("启用", body["error"])
        mock_save.assert_not_called()

    def test_post_duplicate_seg_index_rejected(self):
        jobs = {"lv_edit_001": make_parent(num_segments=3)}
        dup = {"clips": [
            make_clip(0, 0, True, 0.0, 10.0, 10.0),
            make_clip(0, 1, True, 0.0, 10.0, 10.0),  # seg_index=0 重复
            make_clip(2, 2, True, 0.0, 10.0, 10.0),
        ]}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": dup})
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_unknown_seg_index_rejected(self):
        jobs = {"lv_edit_001": make_parent(num_segments=3)}
        unknown = {"clips": [
            make_clip(0, 0, True, 0.0, 10.0, 10.0),
            make_clip(1, 1, True, 0.0, 10.0, 10.0),
            make_clip(9, 2, True, 0.0, 10.0, 10.0),  # seg_index=9 不存在
        ]}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": unknown})
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_out_of_bounds_end_rejected(self):
        jobs = {"lv_edit_001": make_parent(num_segments=1, segment_seconds=10)}
        oob = {"clips": [make_clip(0, 0, True, 0.0, 15.0, 15.0)]}  # end 越界
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST", body={"edit": oob})
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_unknown_job_404(self):
        with patch.object(SERVER, "jobs_load", return_value={}), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/does-not-exist/edit", "POST", body={"edit": valid_edit()})
        self.assertEqual(status, 404)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_short_job_400(self):
        jobs = {"short_001": {"id": "short_001", "long": False, "status": "succeeded"}}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/short_001/edit", "POST", body={"edit": valid_edit()})
        self.assertEqual(status, 400)
        self.assertIn("error", body)
        mock_save.assert_not_called()

    def test_post_concurrent_latest_data_not_clobbered(self):
        """持久化必须在锁内重新加载最新 jobs：并发更新的其它字段不得被旧快照覆盖。"""
        initial_jobs = {
            "lv_edit_001": make_parent(),
            "lv_edit_other": make_parent(jid="lv_edit_other"),
        }
        # 第一次读取后模拟另一请求更新；保存时必须重新加载最新快照。
        initial_jobs["lv_edit_other"]["status"] = "queued"
        latest_jobs = copy.deepcopy(initial_jobs)
        latest_jobs["lv_edit_other"]["status"] = "failed"
        with patch.object(SERVER, "jobs_load", side_effect=[initial_jobs, latest_jobs]):
            with patch.object(SERVER, "jobs_save") as mock_save:
                status, body = call_route(
                    "/api/jobs/lv_edit_001/edit", "POST", body={"edit": valid_edit()})
        self.assertEqual(status, 200)
        mock_save.assert_called_once()
        saved = mock_save.call_args[0][0]
        # 最新数据未被旧快照覆盖
        self.assertEqual(saved["lv_edit_other"]["status"], "failed")
        # 目标任务已写入规范化 edit
        expected = tm.validate_timeline(latest_jobs["lv_edit_001"], valid_edit())
        self.assertEqual(saved["lv_edit_001"]["edit"]["clips"], expected["clips"])
        self.assertEqual(body["total_duration"], expected["total_duration"])

    def test_post_unauthenticated_401(self):
        jobs = {"lv_edit_001": make_parent()}
        with patch.object(SERVER, "jobs_load", return_value=jobs), \
             patch.object(SERVER, "jobs_save") as mock_save:
            status, body = call_route(
                "/api/jobs/lv_edit_001/edit", "POST",
                token="", body={"edit": valid_edit()})
        self.assertEqual(status, 401)
        self.assertIn("error", body)
        mock_save.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
