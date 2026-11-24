import io
import unittest

from PIL import Image, ImageDraw
import video_boundary_qa


def jpeg(kind):
    image = Image.new("RGB", (320, 180), (20, 24, 28))
    draw = ImageDraw.Draw(image)
    if kind == "tree":
        draw.rectangle((20, 20, 45, 160), fill=(80, 70, 55))
        draw.line((32, 55, 90, 20), fill=(90, 95, 70), width=8)
        draw.arc((130, 10, 210, 90), 180, 330, fill=(190, 190, 180), width=5)
    elif kind == "stairs":
        for y in range(35, 160, 18):
            draw.line((20, y, 250, y - 35), fill=(190, 150, 110), width=9)
    stream = io.BytesIO(); image.save(stream, format="JPEG", quality=92)
    return stream.getvalue()


class BoundaryQATests(unittest.TestCase):
    def test_identical_frames_pass(self):
        result = video_boundary_qa.compare_frame_bytes(jpeg("tree"), jpeg("tree"))
        self.assertEqual(result["status"], "pass")
        self.assertGreaterEqual(result["similarity"], video_boundary_qa.PASS_THRESHOLD)

    def test_different_scene_is_failed(self):
        result = video_boundary_qa.compare_frame_bytes(jpeg("tree"), jpeg("stairs"))
        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["similarity"] < video_boundary_qa.FAIL_THRESHOLD or
                        result["normalized_mae"] >= video_boundary_qa.FAIL_MAE_THRESHOLD)

    def test_single_clip_requires_no_boundary_checks(self):
        report = video_boundary_qa.check_boundaries(["unused.mp4"])
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["checked"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
