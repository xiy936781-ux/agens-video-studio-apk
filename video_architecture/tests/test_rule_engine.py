from __future__ import annotations
import copy, json, tempfile, unittest
from pathlib import Path
from video_architecture.rules import RuleEngine, RuleEngineError
from video_architecture.registry import get_model_capability, workflow_profiles


def project_fixture(genre="abstract", durations=(7.5, 4.5), beat_counts=(2, 1)):
    shots=[]; total=0.0
    for i,(duration,count) in enumerate(zip(durations,beat_counts),1):
        edges=[]; cursor=0.0
        for j in range(count):
            span=duration/count
            edges.append({"id":f"beat_{i}_{j+1}","order":j,"start_seconds":cursor,
                          "end_seconds":cursor+span,"action":f"visible event {i}-{j+1}"})
            cursor += span
        shots.append({"id":f"shot_{i}","order":i-1,"duration_seconds":duration,"beats":edges})
        total += duration
    return {"schema_version":1,"project_id":"project_demo","title":"Fixture",
            "genre":genre,"duration_seconds":total,
            "sequences":[{"id":"sequence_main","order":0,"duration_seconds":total,
                          "scenes":[{"id":"scene_main","order":0,"shots":shots}]}],
            "entities":[{"id":"entity_main","type":"subject","name":"Main subject"}],
            "assets":[],"provenance":{"created_by":"tests","created_at":"2026-11-20","source_brief":"fixture"}}


class RuleEngineTests(unittest.TestCase):
    def setUp(self): self.engine=RuleEngine()

    def test_universal_rules_allow_arbitrary_genres_durations_shot_lengths_and_beat_counts(self):
        variants=[
            project_fixture("music_video",(3.25,8.75,2.0),(1,4,2)),
            project_fixture("documentary",(12.0,5.5),(5,1)),
            project_fixture("abstract_visual",(1.2,2.8,6.0),(1,1,7)),
            project_fixture("product_demo",(9.0,),(6,)),
        ]
        for project in variants:
            with self.subTest(genre=project["genre"],duration=project["duration_seconds"]):
                result=self.engine.evaluate(project,"universal_video_v1")
                self.assertEqual(result["status"],"pass",result["issues"])
                self.assertNotIn("workflow.duration_allowed",result["rules_executed"])
                self.assertNotIn("workflow.fixed_shot_duration",result["rules_executed"])
                self.assertNotIn("workflow.fixed_beat_count",result["rules_executed"])

    def test_legacy_rule_set_inherits_universal_rules_and_adds_current_constraints(self):
        result=self.engine.evaluate(project_fixture("short_film",(10,10,10),(3,3,3)),"agnes_long_video_legacy_v1",
            context={"model_capability":get_model_capability("agnes-video-2.5-flash"),"segment_durations_seconds":[10,10,10]})
        self.assertEqual(result["status"],"pass",result["issues"])
        for rule in ("identity.unique_ids","timeline.duration_consistency","workflow.duration_allowed","workflow.fixed_shot_duration","workflow.fixed_beat_count","model.segment_capability"):
            self.assertIn(rule,result["rules_executed"])

    def test_legacy_profile_fails_only_when_configured_compatibility_rules_are_violated(self):
        p=project_fixture("short_film",(8,12,10),(2,3,3))
        result=self.engine.evaluate(p,"agnes_long_video_legacy_v1",
            context={"model_capability":get_model_capability("agnes-video-2.5"),"segment_durations_seconds":[8,12,10]})
        self.assertEqual(result["status"],"blocked")
        failed={x["rule_id"] for x in result["issues"]}
        self.assertIn("workflow.fixed_shot_duration",failed)
        self.assertIn("workflow.fixed_beat_count",failed)

    def test_model_capability_rule_rejects_out_of_range_segment(self):
        result=self.engine.evaluate(project_fixture("short_film",(10,10,10),(3,3,3)),"agnes_long_video_legacy_v1",
            context={"model_capability":get_model_capability("agnes-video-2.5-flash"),"segment_durations_seconds":[10,13,10]})
        self.assertEqual(result["status"],"blocked")
        self.assertIn("model.segment_capability",{x["rule_id"] for x in result["issues"]})

    def test_universal_rule_set_allows_untimed_beats_but_timing_bounds_reject_invalid_timing(self):
        p=project_fixture("art",(12.0,),(4,))
        p["sequences"][0]["scenes"][0]["shots"][0]["beats"][0]["start_seconds"]=None
        p["sequences"][0]["scenes"][0]["shots"][0]["beats"][0]["end_seconds"]=None
        self.assertEqual(self.engine.evaluate(p)["status"],"pass")
        p["sequences"][0]["scenes"][0]["shots"][0]["beats"][1]["end_seconds"]=99
        result=self.engine.evaluate(p)
        self.assertEqual(result["status"],"blocked")
        self.assertIn("timeline.beat_timing_bounds",{x["rule_id"] for x in result["issues"]})

    def test_optional_coverage_rule_can_be_enabled_by_profile_override(self):
        p=project_fixture("animation",(10.0,),(2,))
        beats=p["sequences"][0]["scenes"][0]["shots"][0]["beats"]
        beats[1]["start_seconds"] += 0.5
        result=self.engine.evaluate(p,"universal_video_v1",overrides={"timeline.beat_coverage":{"enabled":True}})
        self.assertEqual(result["status"],"blocked")
        self.assertIn("timeline.beat_coverage",{x["rule_id"] for x in result["issues"]})

    def test_stable_issue_identity_is_repeatable_and_not_array_index_based(self):
        p=project_fixture("documentary",(5.0,),(1,))
        p["sequences"][0]["scenes"][0]["shots"][0]["entity_refs"]=["missing_entity"]
        one=self.engine.evaluate(p); two=self.engine.evaluate(p)
        self.assertEqual(one["issues"],two["issues"])
        issue=next(x for x in one["issues"] if x["rule_id"]=="references.resolve")
        self.assertEqual(issue["entity_id"],"shot_1")
        self.assertEqual(issue["field_path"],"shot:shot_1.entity_refs")
        self.assertNotIn("[0]",issue["field_path"])

    def test_severity_can_be_downgraded_without_hiding_the_finding(self):
        p=project_fixture("short",(5.0,),(1,)); p["sequences"][0]["scenes"][0]["shots"][0]["duration_seconds"]=9
        result=self.engine.evaluate(p,overrides={"timeline.duration_consistency":{"severity":"warning"}})
        self.assertEqual(result["status"],"pass")
        self.assertEqual(result["warning_count"],1)
        self.assertEqual(result["issue_count"],1)

    def test_duplicate_ids_and_unknown_references_are_blockers(self):
        p=project_fixture("animation",(5.0,5.0),(1,1))
        p["sequences"][0]["scenes"][0]["shots"][1]["id"]="shot_1"
        p["sequences"][0]["scenes"][0]["shots"][1]["entity_refs"]=["does_not_exist"]
        result=self.engine.evaluate(p)
        ids={x["rule_id"] for x in result["issues"]}
        self.assertIn("identity.unique_ids",ids); self.assertIn("references.resolve",ids)

    def test_rule_set_inheritance_and_workflow_profile_bindings_are_valid(self):
        legacy=self.engine.rule_sets["agnes_long_video_legacy_v1"]
        inherited={x["rule_id"] for x in legacy["rules"]}
        self.assertIn("identity.unique_ids",inherited)
        self.assertIn("workflow.fixed_beat_count",inherited)
        self.assertIn("agnes_long_video_legacy_v1",{x["rule_set_id"] for x in workflow_profiles().values()})

    def test_unknown_rule_set_override_and_model_context_fail_closed(self):
        p=project_fixture()
        with self.assertRaisesRegex(RuleEngineError,"unknown_rule_set"):
            self.engine.evaluate(p,"does_not_exist")
        with self.assertRaisesRegex(RuleEngineError,"override_for_unregistered_rule"):
            self.engine.evaluate(p,overrides={"invented.rule": {"enabled":False}})
        result=self.engine.evaluate(project_fixture("film",(10,10,10),(3,3,3)),"agnes_long_video_legacy_v1")
        self.assertIn("model.segment_capability",{x["rule_id"] for x in result["issues"]})

    def test_rule_sets_are_topologically_ordered_by_declared_rule_dependencies(self):
        for rule_set in self.engine.rule_sets.values():
            positions={x["rule_id"]:i for i,x in enumerate(rule_set["rules"])}
            for row in rule_set["rules"]:
                for dep in row.get("depends_on",[]):
                    self.assertLess(positions[dep],positions[row["rule_id"]])

    def test_rule_engine_rejects_rule_dependency_cycles(self):
        data={"schema_version":1,"rule_sets":[{"rule_set_id":"cycle","rules":[
            {"rule_id":"a","depends_on":["b"],"enabled":True,"parameters":{}},
            {"rule_id":"b","depends_on":["a"],"enabled":True,"parameters":{}}]}]}
        validators={"a":lambda p,c:[],"b":lambda p,c:[]}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"rules.json"; path.write_text(json.dumps(data),encoding="utf-8")
            with self.assertRaisesRegex(RuleEngineError,"rule_dependency_cycle"):
                RuleEngine(validators=validators,rule_sets_path=path)

    def test_rule_engine_rejects_inheritance_cycles(self):
        data={"schema_version":1,"rule_sets":[
            {"rule_set_id":"a","extends":"b","rules":[]},
            {"rule_set_id":"b","extends":"a","rules":[]}]}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"rules.json"; path.write_text(json.dumps(data),encoding="utf-8")
            with self.assertRaisesRegex(RuleEngineError,"rule_set_inheritance_cycle"):
                RuleEngine(rule_sets_path=path)

if __name__ == "__main__": unittest.main()
