"""Keyframe mode must not retain stale <Picture N> references."""
import tempfile
import unittest
from pathlib import Path

import character_consistency


class CharacterKeyframeBodyTests(unittest.TestCase):
    def test_keyframe_body_uses_previous_frame_and_text_identity_bible(self):
        data = Path(tempfile.mkdtemp(prefix="agnes_keyframe_body_"))
        parent = {
            "model": "agnes-video-2.5-flash", "segment_seconds": 10,
            "characters": [{"id": "CHAR_001", "name": "小雨",
                            "appearance": "黑色齐肩发，椭圆脸", "wardrobe": "米色风衣",
                            "reference_numbers": [1]}],
            "character_reference_assets": [{"index": 1, "relative_path": "missing.jpg",
                                             "mime": "image/jpeg"}],
        }
        first_frame = "https://drive.usercontent.google.com/download?id=test-image&export=download"
        body = character_consistency.build_body(data, parent, "接着走进书店", first_frame=first_frame)
        self.assertEqual(body["mode"], "keyframe")
        self.assertEqual(body["first_frame"], first_frame)
        self.assertNotIn("images", body)
        self.assertNotIn("<Picture 1>", body["prompt"])
        self.assertIn("黑色齐肩发", body["prompt"])
        self.assertIn("当前首帧承接上一镜头末帧", body["prompt"])


    def test_dual_keyframe_body_sends_both_public_urls_seed_and_ratio(self):
        parent = {"model": "agnes-video-2.5-flash", "segment_seconds": 10,
                  "seed": 98231, "aspect_ratio": "16:9"}
        first = "https://cdn.example/k0.jpg"
        last = "https://cdn.example/k1.jpg"
        body = character_consistency.build_body(Path(tempfile.mkdtemp()), parent,
                                                "沿同一条楼廊缓慢前进",
                                                first_frame=first, last_frame=last)
        self.assertEqual(body["mode"], "keyframe")
        self.assertEqual(body["first_frame"], first)
        self.assertEqual(body["last_frame"], last)
        self.assertEqual(body["seed"], 98231)
        self.assertEqual(body["aspect_ratio"], "16:9")
        self.assertNotIn("images", body)

    def test_tail_frame_only_is_valid_and_invalid_last_frame_is_rejected(self):
        parent = {"model": "agnes-video-2.5", "segment_seconds": 10}
        last = "https://cdn.example/k1.jpg"
        body = character_consistency.build_body(Path(tempfile.mkdtemp()), parent,
                                                "缓慢仰拍月亮", last_frame=last)
        self.assertEqual(body["mode"], "keyframe")
        self.assertEqual(body["last_frame"], last)
        self.assertNotIn("first_frame", body)
        with self.assertRaises(ValueError):
            character_consistency.build_body(Path(tempfile.mkdtemp()), parent,
                                             "invalid", first_frame="https://ok.example/a.jpg",
                                             last_frame="http://bad.example/b.jpg")

    def test_invalid_keyframe_payload_is_rejected(self):
        parent = {"model": "agnes-video-2.5-flash", "segment_seconds": 10}
        for value in ("data:image/jpeg;base64,abc", "http://example.com/a.jpg",
                      "https://localhost/a.jpg", "https://user:pass@example.com/a.jpg"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                character_consistency.build_body(Path(tempfile.mkdtemp()), parent,
                                                 "continue", first_frame=value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
