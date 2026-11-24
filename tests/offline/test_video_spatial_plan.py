import copy
import json
import unittest
from pathlib import Path

import video_spatial_plan

ROOT = Path(__file__).resolve().parents[2]


class SpatialPlanTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads((ROOT / "data/spatial_plans/wuyandushang_xilou_v1.json").read_text(encoding="utf-8"))

    def test_project_plan_has_seven_anchors_and_connected_six_shot_route(self):
        plan = video_spatial_plan.validate_spatial_plan(self.raw, 6)
        self.assertEqual(len(plan["anchors"]), 7)
        self.assertEqual(len(plan["shots"]), 6)
        self.assertEqual(plan["keyframe_urls"], [])
        prompt = video_spatial_plan.append_segment_prompt("测试镜头", plan, 0)
        self.assertIn("西楼一层楼梯入口", prompt)
        self.assertIn("不得切镜", prompt)

    def test_disconnected_camera_path_is_rejected(self):
        broken = copy.deepcopy(self.raw)
        broken["shots"][3]["start_pose"] = "突然出现在院子中央"
        with self.assertRaisesRegex(ValueError, "空间路径断开"):
            video_spatial_plan.validate_spatial_plan(broken, 6)

    def test_partial_or_private_keyframe_urls_are_rejected(self):
        partial = copy.deepcopy(self.raw)
        partial["anchors"][0]["image_url"] = "https://cdn.example/k0.jpg"
        with self.assertRaisesRegex(ValueError, "全部提供或全部不提供"):
            video_spatial_plan.validate_spatial_plan(partial, 6)
        private = copy.deepcopy(self.raw)
        for i, anchor in enumerate(private["anchors"]):
            anchor["image_url"] = "https://cdn.example/k%d.jpg" % i
        private["anchors"][2]["image_url"] = "https://localhost/private.jpg"
        with self.assertRaisesRegex(ValueError, "公开访问"):
            video_spatial_plan.validate_spatial_plan(private, 6)

    def test_all_seven_public_anchors_produce_exact_url_sequence(self):
        linked = copy.deepcopy(self.raw)
        for i, anchor in enumerate(linked["anchors"]):
            anchor["image_url"] = "https://cdn.example/k%d.jpg" % i
        result = video_spatial_plan.validate_spatial_plan(linked, 6)
        self.assertEqual(result["keyframe_urls"], ["https://cdn.example/k%d.jpg" % i for i in range(7)])

    def test_seed_is_stable_for_same_task_and_different_for_new_task(self):
        a = video_spatial_plan.stable_seed("poem", "lv_100")
        self.assertEqual(a, video_spatial_plan.stable_seed("poem", "lv_100"))
        self.assertNotEqual(a, video_spatial_plan.stable_seed("poem", "lv_101"))
        self.assertEqual(video_spatial_plan.segment_seed(100, 2), video_spatial_plan.segment_seed(100, 2))
        with self.assertRaises(ValueError):
            video_spatial_plan.stable_seed("poem", "lv_100", True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
