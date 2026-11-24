from __future__ import annotations
import json, unittest
from pathlib import Path
from video_architecture.compat.legacy_plan import legacy_plan_to_project
from video_architecture.director.issue_protocol import (
    IssueProtocolError, canonicalize_reviews, build_repair_contract,
    verify_repair_coverage, validate_patch_scope,
)


def make_plan():
    return {"title":"Protocol sample","target_seconds":8,"source_prompt":"brief",
      "shots":[
       {"shot_number":1,"shot_id":"shot_open","duration_seconds":3,"location":"room A",
        "action_steps":["opens door"],"action_beats":[{"action":"opens door"}]},
       {"shot_number":2,"shot_id":"shot_close","duration_seconds":5,"location":"room B",
        "action_steps":["closes box"],"action_beats":[{"action":"closes box"}]}
      ]}


def reviews():
    return [
      {"reviewer":"story_reviewer","verdict":"revise","score":80,"issues":[
       {"issue_id":"a","shot":2,"severity":"minor","field_path":"shots[1].visual_prompt",
        "evidence":"The object is not visible","diagnosis":"Visibility unclear","repair_request":"Clarify object visibility","repairability":"repairable"}]},
      {"reviewer":"continuity_reviewer","verdict":"revise","score":75,"issues":[
       {"issue_id":"b","shot":2,"severity":"critical","field_path":"plan.shots[99].visual_prompt",
        "evidence":"The object disappears","diagnosis":"Visibility unclear","repair_request":"Make the object visible","repairability":"repairable"}]}
    ]


class ReviewIssueProtocolTests(unittest.TestCase):
    def setUp(self):
        self.plan=make_plan()
        self.project=legacy_plan_to_project(self.plan,project_id="project_protocol",created_at="2026-11-20")

    def test_review_findings_are_grouped_by_stable_shot_id_not_array_index(self):
        issues=canonicalize_reviews(reviews(),self.plan,self.project)
        self.assertEqual(len(issues),1)
        row=issues[0]
        self.assertEqual(row["entity_ref"],{"kind":"shot","id":"shot_close"})
        self.assertEqual(row["field_path"],"shot:shot_close.visual_prompt")
        self.assertEqual(row["severity"],"critical")
        self.assertEqual(set(row["reviewers"]),{"story_reviewer","continuity_reviewer"})
        self.assertNotIn("[99]",row["field_path"])

    def test_array_element_paths_collapse_to_the_stable_collection_field(self):
        data=[{"reviewer":"action_reviewer","issues":[{"shot":1,"severity":"major",
            "field_path":"shots[0].action_steps[2]","diagnosis":"Bad action","evidence":"x"}]}]
        row=canonicalize_reviews(data,self.plan,self.project)[0]
        self.assertEqual(row["field_path"],"shot:shot_open.action_steps")

    def test_canonical_repair_contract_has_stable_identity_and_legacy_boundary_only(self):
        issues=canonicalize_reviews(reviews(),self.plan,self.project)
        contract=build_repair_contract(issues,2)
        self.assertEqual(contract["identity_authority"],"entity_ref.id")
        self.assertEqual(contract["scope_entity_ids"],["shot_close"])
        self.assertEqual(contract["issues"][0]["entity_ref"]["id"],"shot_close")
        self.assertNotIn("shots[99]",contract["issues"][0]["field_path"])
        validate_patch_scope(contract,[{"shot_number":2,"updates":{"visual_prompt":"updated"}}])
        with self.assertRaisesRegex(IssueProtocolError,"outside_authorized_scope"):
            validate_patch_scope(contract,[{"shot_number":1,"updates":{"visual_prompt":"updated"}}])
        with self.assertRaisesRegex(IssueProtocolError,"fields_outside_authorized_scope"):
            validate_patch_scope(contract,[{"shot_number":2,"updates":{"action_steps":["unauthorized"]}}])

    def test_stable_coverage_requires_a_real_change_to_the_identified_field(self):
        issues=canonicalize_reviews(reviews(),self.plan,self.project)
        contract=build_repair_contract(issues,2)
        after={**self.plan,"shots":[dict(x) for x in self.plan["shots"]]}
        after["shots"][1]["visual_prompt"]="Object remains visible in the entire shot"
        result=verify_repair_coverage(self.plan,after,contract)
        self.assertTrue(result["all_issues_covered"],result)
        unchanged=verify_repair_coverage(self.plan,self.plan,contract)
        self.assertFalse(unchanged["all_issues_covered"])
        self.assertEqual(len(unchanged["unresolved"]),1)

    def test_stable_coverage_checks_nested_fields_without_using_array_positions(self):
        plan=make_plan(); plan["shots"][0]["state_contract"]={"prop_start":"empty"}
        project=legacy_plan_to_project(plan,project_id="project_nested",created_at="now")
        raw=[{"reviewer":"continuity_reviewer","issues":[{"shot":1,"field_path":"shots[0].state_contract.prop_start","diagnosis":"Wrong state"}]}]
        issues=canonicalize_reviews(raw,plan,project)
        contract=build_repair_contract(issues,1)
        self.assertEqual(contract["issues"][0]["field_path"],"shot:shot_open.state_contract.prop_start")
        after={**plan,"shots":[dict(x) for x in plan["shots"]]}
        after["shots"][0]["state_contract"]={"prop_start":"on table"}
        self.assertTrue(verify_repair_coverage(plan,after,contract)["all_issues_covered"])

    def test_deep_array_paths_collapse_to_stable_collection_identity(self):
        raw=[{"reviewer":"continuity_reviewer","issues":[{"shot":1,
            "field_path":"shots[0].action_beats[2].hand_tool_state.participants.CHAR_001.left_hand.after",
            "diagnosis":"Hand continuity mismatch"}]}]
        row=canonicalize_reviews(raw,self.plan,self.project)[0]
        self.assertEqual(row["field_path"],"shot:shot_open.action_beats")
        self.assertNotRegex(row["field_path"],r"\[\d+\]")

    def test_missing_field_path_fails_closed(self):
        with self.assertRaisesRegex(IssueProtocolError,"missing a field path"):
            canonicalize_reviews([{"reviewer":"reviewer","issues":[{"shot":1}]}],self.plan,self.project)

    def test_unsupported_review_field_is_kept_as_nonrepairable(self):
        raw=[{"reviewer":"story_reviewer","issues":[{"shot":1,"field_path":"shots[0].genre",
            "diagnosis":"Genre mismatch"}]}]
        row=canonicalize_reviews(raw,self.plan,self.project)[0]
        self.assertEqual(row["repairability"],"not_repairable")
        with self.assertRaisesRegex(IssueProtocolError,"not_repairable"):
            build_repair_contract([row],1)

    def test_unresolvable_shot_number_fails_closed(self):
        with self.assertRaisesRegex(IssueProtocolError,"unknown shot number"):
            canonicalize_reviews([{"reviewer":"reviewer","issues":[{"shot":9,"field_path":"shots[8].x"}]}],self.plan,self.project)

    def test_nonrepairable_finding_is_preserved_for_a_no_patch_decision(self):
        raw=[{"reviewer":"feasibility_reviewer","issues":[{"shot":1,"field_path":"shots[0].action_steps",
              "repairability":"not_repairable","diagnosis":"Physical impossibility"}]}]
        row=canonicalize_reviews(raw,self.plan,self.project)[0]
        self.assertEqual(row["repairability"],"not_repairable")

    def test_issue_and_repair_json_schemas_are_valid_json(self):
        root=Path(__file__).resolve().parents[1]/"contracts"
        for name in ("review_issue.schema.json","repair_contract.schema.json"):
            json.loads((root/name).read_text(encoding="utf-8"))

if __name__ == "__main__": unittest.main()
