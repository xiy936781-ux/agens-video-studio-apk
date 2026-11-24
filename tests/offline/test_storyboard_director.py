import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import storyboard_director as sd


def sample_plan(n=3):
    return {
        "title": "雨夜书店", "story_summary": "女孩在雨夜发现书店，进入其中避雨。",
        "visual_bible": {"setting": "雨夜中国老街书店", "style": "真人实拍电影质感",
            "palette_lighting": "冷蓝雨夜与暖黄室内灯", "environment": "湿石板路、雨滴、木质书架",
            "props": "透明雨伞、木门、书", "sound_design": "雨声、脚步、门铃，无对白"},
        "characters": [{"id": "CHAR_001", "name": "女主角", "appearance": "黑色齐肩发", "wardrobe": "米色风衣",
            "continuity_rules": ["脸与发型保持一致", "服装保持一致"]}],
        "shots": [{"duration_seconds": 10, "dramatic_purpose": "建立人物与街道", "location": "老街",
            "framing": "低机位远景", "camera_movement": "缓慢推进", "opening_state": "人物在街道远端撑伞",
            "action_steps": ["人物开始向前走", "人物经过路灯", "人物走到书店门前"],
            "closing_state": "人物站在书店门前，伞仍打开", "transition_to_next": "镜头跟到橱窗侧面",
            "visual_prompt": "人物沿湿石板路走向书店", "sound_notes": "雨声与脚步声",
            "quality_checks": ["动作连续", "人物外观稳定"]} for _ in range(n)]}


class StoryboardDirectorTests(unittest.TestCase):
    def test_normalize_creates_explicit_cross_shot_handoffs(self):
        raw = sample_plan(3)
        plan = sd.validate_plan(raw, 30, source_prompt="雨夜书店")
        self.assertEqual(len(plan["shots"]), 3)
        self.assertEqual(plan["shots"][1]["continuity_from_previous"], plan["shots"][0]["closing_state"])
        self.assertTrue(plan["shots"][-1]["finale"])
        prompts = sd.build_segment_prompts(plan)
        self.assertEqual(len(prompts), 3)
        self.assertIn(plan["shots"][0]["closing_state"], prompts[1])
        self.assertIn("动作时间分配", prompts[0])
        self.assertIn("不生成乱码语音", prompts[2])

    def test_camera_coverage_survives_storyboard_normalization(self):
        raw = sample_plan(3)
        coverage = {"visible_zone_ids": ["ENTRY"], "visible_actor_ids": ["CHAR_001"],
                    "offscreen_actor_ids": [], "route_segments": [],
                    "framing_priority": "balanced", "geometry_note": "固定机位覆盖入口，人物无明显遮挡且主体尺度可辨。"}
        raw["shots"][0]["camera_coverage"] = coverage
        plan = sd.validate_plan(raw, 30, source_prompt="雨夜书店")
        self.assertEqual(plan["shots"][0]["camera_coverage"], coverage)

    def test_six_shot_plan_and_prompts(self):
        plan = sd.validate_plan(sample_plan(6), 60, source_prompt="故事")
        self.assertEqual(len(sd.build_segment_prompts(plan)), 6)
        self.assertEqual(plan["shots"][5]["shot_number"], 6)

    def test_reject_wrong_shot_count_and_duration(self):
        with self.assertRaises(sd.StoryboardPlanError):
            sd.validate_plan(sample_plan(2), 30, source_prompt="x")
        raw = sample_plan(3)
        raw["shots"][1]["duration_seconds"] = 8
        with self.assertRaises(sd.StoryboardPlanError):
            sd.validate_plan(raw, 30, source_prompt="x")

    def test_variable_action_step_count_is_accepted_but_empty_is_rejected(self):
        raw = sample_plan(3)
        raw["shots"][0]["action_steps"] = ["只站着"]
        plan = sd.validate_plan(raw, 30, source_prompt="x")
        self.assertEqual(plan["shots"][0]["action_steps"], ["只站着"])
        raw = sample_plan(3)
        raw["shots"][0]["action_steps"] = []
        with self.assertRaises(sd.StoryboardPlanError):
            sd.validate_plan(raw, 30, source_prompt="x")

    def test_planner_uses_expected_endpoint_and_does_not_create_video(self):
        seen = {}
        def fake_call(method, url, token, body, timeout=90):
            seen.update(method=method, url=url, token=token, body=body, timeout=timeout)
            return 200, {"choices": [{"message": {"content": json.dumps(sample_plan(3), ensure_ascii=False)}}]}
        plan = sd.create_plan("雨夜书店", 30, "agnes-video-2.5-flash", "dummy", fake_call)
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["url"], sd.CHAT_ENDPOINT)
        self.assertEqual(seen["body"]["model"], sd.TEXT_MODEL)
        self.assertNotIn("/videos", seen["url"])
        self.assertEqual(plan["target_seconds"], 30)

    def test_user_character_bible_is_authoritative(self):
        raw = sample_plan(3)
        supplied = [{"id": "CHAR_001", "name": "女主角", "appearance": "用户锁定的短黑发", "wardrobe": "蓝色外套"}]
        plan = sd.validate_plan(raw, 30, supplied, "雨夜")
        self.assertEqual(plan["characters"][0]["appearance"], "用户锁定的短黑发")
        self.assertEqual(plan["characters"][0]["wardrobe"], "蓝色外套")

    def test_reject_wrong_output_format(self):
        with self.assertRaises(sd.StoryboardPlanError):
            sd._extract_json({"choices": [{"message": {"content": "not json"}}]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
