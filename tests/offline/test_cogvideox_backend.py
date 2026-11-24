"""Offline contract tests for the direct Zhipu CogVideoX-Flash adapter."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import cogvideox_backend as backend


class CogVideoXParameterTests(unittest.TestCase):
    def test_resolution_presets(self):
        self.assertEqual(backend.normalize_cogvideox_size("720p"), "1280x720")
        self.assertEqual(backend.normalize_cogvideox_size("1920x1080"), "1920x1080")
        self.assertEqual(backend.normalize_cogvideox_size("4k"), "3840x2160")
        with self.assertRaises(ValueError):
            backend.normalize_cogvideox_size("7680x4320")

    def test_fps_only_30_or_60(self):
        self.assertEqual(backend.normalize_cogvideox_fps("30"), 30)
        self.assertEqual(backend.normalize_cogvideox_fps(60), 60)
        for value in (24, 50, True, "30.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                backend.normalize_cogvideox_fps(value)

    def test_quality_and_duration(self):
        self.assertEqual(backend.normalize_cogvideox_quality(None), "speed")
        self.assertEqual(backend.normalize_cogvideox_quality("quality"), "quality")
        self.assertEqual(backend.normalize_cogvideox_duration("5"), 5)
        self.assertEqual(backend.normalize_cogvideox_duration(10), 10)
        with self.assertRaises(ValueError):
            backend.normalize_cogvideox_quality("ultra")
        with self.assertRaises(ValueError):
            backend.normalize_cogvideox_duration(8)

    @patch.object(backend, "_http_json", return_value=(202, {"id": "task-test-001"}))
    def test_submit_sends_quality_and_all_selected_parameters(self, mocked):
        result = backend.submit_cogvideox_task(
            prompt="test prompt", api_key="not-a-real-key", quality="quality",
            size="3840x2160", fps=60, duration=10, with_audio=False,
            image_url="https://images.example.test/frame.png")
        self.assertTrue(result["ok"])
        self.assertEqual(result["task_id"], "task-test-001")
        args, kwargs = mocked.call_args
        self.assertEqual(args[0], "POST")
        self.assertTrue(args[1].endswith("/videos/generations"))
        payload = args[3]
        self.assertEqual(payload["model"], "cogvideox-flash")
        self.assertEqual(payload["quality"], "quality")
        self.assertEqual(payload["size"], "3840x2160")
        self.assertEqual(payload["fps"], 60)
        self.assertEqual(payload["duration"], 10)
        self.assertFalse(payload["with_audio"])
        self.assertEqual(payload["image_url"], "https://images.example.test/frame.png")

    @patch.object(backend, "_http_json")
    def test_invalid_settings_never_call_provider(self, mocked):
        with self.assertRaises(ValueError):
            backend.submit_cogvideox_task(prompt="test", api_key="x", fps=24)
        mocked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
