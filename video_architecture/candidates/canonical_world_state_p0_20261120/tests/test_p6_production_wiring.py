from __future__ import annotations
import json, sys, tempfile, unittest
from pathlib import Path

CANDIDATE = Path(__file__).resolve().parents[1]
REPO = CANDIDATE.parents[2]
sys.path.insert(0, str(CANDIDATE))
sys.path.insert(0, str(CANDIDATE / "tests"))
from shadow_observer import observe_completed_plan
from shadow_sink import append_shadow_report, LOG_NAME
from offline_pipeline_p6 import run_legacy_plan_p6
from offline_pipeline_p6_1 import run_legacy_plan_p6_1
from test_p6_adapter_enhancement import coffee_plan

class P6ProductionWiringTests(unittest.TestCase):
    def test_p6_validator_runs_inside_existing_advisory_observer_and_writes_profile(self):
        plan = coffee_plan()
        plan["ai_quality_gate"] = {"status": "blocked", "delivery_allowed": False}
        before = json.loads(json.dumps(plan, ensure_ascii=False))
        report = observe_completed_plan(plan, "雨夜咖啡店短片", enabled=True, validator=run_legacy_plan_p6)
        report["validator_profile"] = "p6"
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["shadow_status"], "pass")
        self.assertEqual(report["stage_statuses"]["P1_legacy_mapping"], "pass")
        self.assertTrue(report["source_plan_unchanged"])
        self.assertTrue(report["delivery_gate_unchanged"])
        self.assertEqual(plan, before)
        self.assertEqual(report["provider_calls"], 0)
        self.assertEqual(report["vision_calls"], 0)
        self.assertEqual(report["video_calls"], 0)
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(append_shadow_report(d, report, production_outcome="blocked"))
            record = json.loads((Path(d) / LOG_NAME).read_text(encoding="utf-8").strip())
            self.assertEqual(record["validator_profile"], "p6")
            self.assertNotIn("prompt", record)
            self.assertNotIn("plan", record)

    def test_p6_and_p6_1_emit_separate_comparable_shadow_events(self):
        plan = coffee_plan()
        plan["shots"][0]["action_beats"].extend([
            {"subject":"CHAR_002", "action":"侧身跨过门槛进入店内", "object":"门槛与店内空间", "visible_result":"客人完全进入店内", "hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
            {"subject":"CHAR_002", "action":"站定并抬头，店内暖光映照面部", "object":"店内暖光", "visible_result":"客人注视吧台方向", "hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
            {"subject":"CHAR_002", "action":"微微低头向店员点头致谢", "object":"无", "visible_result":"客人头部轻点", "hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
            {"subject":"CHAR_001", "action":"咖啡杯热气升腾，雨滴沿玻璃门流动", "object":"热气与雨滴", "visible_result":"热气袅袅，雨滴清晰", "hand_tool_state":{"participants":{"CHAR_001":{},"CHAR_002":{}}}},
        ])
        reports = []
        for profile, validator in (("p6", run_legacy_plan_p6), ("p6_1", run_legacy_plan_p6_1)):
            report = observe_completed_plan(plan, "雨夜咖啡店短片", enabled=True, validator=validator)
            report["validator_profile"] = profile
            reports.append(report)
        self.assertEqual(reports[0]["stage_statuses"]["P1_legacy_mapping"], "blocked")
        self.assertEqual(reports[1]["stage_statuses"]["P1_legacy_mapping"], "pass")
        self.assertTrue(all(r["source_plan_unchanged"] and r["delivery_gate_unchanged"] for r in reports))
        self.assertTrue(all(r["provider_calls"] == r["vision_calls"] == r["video_calls"] == 0 for r in reports))
        with tempfile.TemporaryDirectory() as d:
            for report in reports:
                self.assertTrue(append_shadow_report(d, report, production_outcome="blocked"))
            records = [json.loads(x) for x in (Path(d) / LOG_NAME).read_text().splitlines()]
            self.assertEqual([x["validator_profile"] for x in records], ["p6", "p6_1"])
            self.assertEqual(records[0]["source_plan_sha256"], records[1]["source_plan_sha256"])

    def test_server_exposes_independent_p6_flag_nested_under_p5(self):
        source = (REPO / "server.py").read_text(encoding="utf-8")
        start = source.index("def _process_ai_director_task(")
        end = source.index("def _ai_director_task_worker_loop", start)
        worker = source[start:end]
        self.assertIn('shadow_config.get("ai_director_p5_shadow_enabled") is True', worker)
        self.assertIn('shadow_config.get("ai_director_p6_shadow_enabled") is True', worker)
        self.assertIn('validators.append(("p6", run_legacy_plan_p6))', worker)
        self.assertIn('shadow_report["validator_profile"] = validator_profile', worker)
        self.assertIn('"ai_director_p6_shadow_enabled": c.get("ai_director_p6_shadow_enabled") is True', source)
        self.assertIn('"ai_director_p6_1_shadow_enabled": c.get("ai_director_p6_1_shadow_enabled") is True', source)
        self.assertIn('"ai_director_p6_1_shadow_enabled" in d and not isinstance(d["ai_director_p6_1_shadow_enabled"], bool)', source)
        self.assertIn('validators.append(("p6", run_legacy_plan_p6))', worker)
        self.assertIn('validators.append(("p6_1", run_legacy_plan_p6_1))', worker)
        self.assertIn('validator_profile + ":" + str(shadow_report.get("event_id") or "")', worker)

if __name__ == "__main__":
    unittest.main(verbosity=2)
