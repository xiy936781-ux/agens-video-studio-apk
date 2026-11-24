"""Offline tests for secure keyframe-continuity asset handling."""
import base64
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import video_continuity as VC


JPEG = b"\xff\xd8\xff" + b"unit-test-frame" + b"\xff\xd9"


class VideoContinuityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="agnes_continuity_"))
        self.data = self.root / "data"
        self.out = self.root / "out"
        self.data.mkdir(); self.out.mkdir()

    def test_save_and_load_private_frame(self):
        meta = VC.save_frame(self.data, "lv_1794650000000", 0, JPEG)
        path = self.data / meta["relative_path"]
        self.assertEqual(path.read_bytes(), JPEG)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(VC.load_frame_data_uri(self.data, meta),
                         "data:image/jpeg;base64," + base64.b64encode(JPEG).decode())

    def test_hash_mismatch_is_rejected(self):
        meta = VC.save_frame(self.data, "lv_1794650000000", 0, JPEG)
        path = self.data / meta["relative_path"]
        path.write_bytes(JPEG + b"tampered")
        with self.assertRaises(VC.ContinuityFrameError):
            VC.load_frame_data_uri(self.data, meta)

    def test_path_escape_is_rejected(self):
        with self.assertRaises(VC.ContinuityFrameError):
            VC.load_frame_data_uri(self.data, {"relative_path": "../../secret.jpg", "sha256": "a" * 64})

    def test_bad_jpeg_is_rejected(self):
        with self.assertRaises(VC.ContinuityFrameError):
            VC.save_frame(self.data, "lv_1794650000000", 0, b"not-a-jpeg")

    def test_prepare_end_frame_downloads_once_then_reuses_cache(self):
        parent = "lv_1794650000000"
        previous = {"status": "succeeded", "url": "https://cdn.example/video.mp4"}
        calls = []
        def fake_download(url, dest):
            calls.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"mock-video")
            return {"ok": True}
        with patch.object(VC, "extract_last_frame_bytes", return_value=JPEG):
            meta = VC.prepare_end_frame(self.data, self.out, parent, 0, previous, fake_download)
            self.assertEqual(VC.prepare_end_frame(self.data, self.out, parent, 0, {
                **previous, "end_frame_reference": meta}, fake_download), meta)
        self.assertEqual(calls, [previous["url"]])



    def test_prepare_rejects_untrusted_parent_path_before_download(self):
        calls = []
        with self.assertRaises(VC.ContinuityFrameError):
            VC.prepare_end_frame(self.data, self.out, "../../escape", 0,
                                 {"url": "https://cdn.example/video.mp4"},
                                 lambda *args: calls.append(args))
        self.assertEqual(calls, [])

    def test_prepare_rejects_url_credentials_before_download(self):
        calls = []
        with self.assertRaises(VC.ContinuityFrameError):
            VC.prepare_end_frame(self.data, self.out, "lv_1794650000000", 0,
                                 {"url": "https://user:pass@cdn.example/video.mp4"},
                                 lambda *args: calls.append(args))
        self.assertEqual(calls, [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "FFmpeg/ffprobe are required for this integration test")
    def test_extract_last_frame_from_real_synthetic_video(self):
        video = self.root / "tiny.mp4"
        result = subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=320x240:d=1", "-c:v", "mpeg4", "-y", str(video)
        ], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-500:])
        raw = VC.extract_last_frame_bytes(video)
        self.assertTrue(raw.startswith(b"\xff\xd8\xff"))
        self.assertLessEqual(len(raw), VC.MAX_FRAME_BYTES)

    def test_publish_end_frame_url_uploads_and_verifies_public_jpeg(self):
        import subprocess
        from unittest.mock import MagicMock
        meta = VC.save_frame(self.data, "lv_1794650000000", 0, JPEG)
        response = MagicMock()
        response.__enter__.return_value = response
        response.headers = {"Content-Type": "image/jpeg"}
        response.read.return_value = JPEG
        response.geturl.return_value = "https://drive.usercontent.google.com/download?id=abc123&export=download"
        completed = [
            subprocess.CompletedProcess([], 0, "", ""),
            subprocess.CompletedProcess([], 0, "https://drive.google.com/open?id=abc123\n", ""),
        ]
        with patch.object(VC.subprocess, "run", side_effect=completed) as run, \
             patch.object(VC.urllib.request, "urlopen", return_value=response):
            url, asset = VC.publish_end_frame_url(self.data, "lv_1794650000000", 0, meta)
        self.assertEqual(url, "https://drive.usercontent.google.com/download?id=abc123&export=download")
        self.assertEqual(asset["sha256"], meta["sha256"])
        self.assertEqual(asset["bytes"], len(JPEG))
        self.assertEqual(run.call_count, 2)
        self.assertIn("copyto", run.call_args_list[0].args[0])
        self.assertIn("--expire", run.call_args_list[1].args[0])

    def test_publish_rejects_non_image_and_revokes_temporary_share(self):
        import subprocess
        from unittest.mock import MagicMock
        meta = VC.save_frame(self.data, "lv_1794650000000", 0, JPEG)
        response = MagicMock()
        response.__enter__.return_value = response
        response.headers = {"Content-Type": "text/html"}
        response.read.return_value = b"login page"
        response.geturl.return_value = "https://drive.usercontent.google.com/download?id=abc123"
        completed = [subprocess.CompletedProcess([], 0, "", ""),
                     subprocess.CompletedProcess([], 0, "https://drive.google.com/open?id=abc123\n", ""),
                     subprocess.CompletedProcess([], 0, "", ""),
                     subprocess.CompletedProcess([], 0, "", "")]
        with patch.object(VC.subprocess, "run", side_effect=completed) as run, \
             patch.object(VC.urllib.request, "urlopen", return_value=response):
            with self.assertRaises(VC.ContinuityFrameError):
                VC.publish_end_frame_url(self.data, "lv_1794650000000", 0, meta)
        self.assertEqual(run.call_count, 4)
        self.assertIn("--unlink", run.call_args_list[2].args[0])
        self.assertIn("deletefile", run.call_args_list[3].args[0])

    def test_revoke_public_frame_unlinks_and_deletes_only_owned_paths(self):
        asset = {
            "provider": "rclone-google-drive",
            "remote_path": "gdrive:AgnesVideoStudio/continuity/lv_1794650000000/seg_00_" + "a" * 16 + ".jpg",
        }
        with patch.object(VC.subprocess, "run", return_value=__import__("subprocess").CompletedProcess([], 0, "", "")) as run:
            self.assertTrue(VC.revoke_public_end_frame(asset))
        self.assertEqual(run.call_count, 2)
        self.assertIn("--unlink", run.call_args_list[0].args[0])
        self.assertIn("deletefile", run.call_args_list[1].args[0])

    def test_revoke_refuses_untrusted_remote_path(self):
        asset = {"provider": "rclone-google-drive",
                 "remote_path": "gdrive:other/lv_1794650000000/seg_00_" + "a" * 16 + ".jpg"}
        with patch.object(VC.subprocess, "run") as run:
            self.assertFalse(VC.revoke_public_end_frame(asset))
            run.assert_not_called()

    def test_frame_size_limit_is_enforced(self):
        with self.assertRaises(VC.ContinuityFrameError):
            VC.save_frame(self.data, "lv_1794650000000", 0,
                          b"\xff\xd8\xff" + b"x" * (VC.MAX_FRAME_BYTES + 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
