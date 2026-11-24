"""Isolated P6.4 pipeline: P6.3 mapping plus cross-shot continuity checks."""
from __future__ import annotations
import copy
from offline_pipeline_p6_3 import run_legacy_plan_p6_3
from cross_shot_continuity_p6_4 import validate_cross_shot_continuity_p6_4


def run_legacy_plan_p6_4(legacy_plan, prompt="", p3_policy=None, require_p3=False):
    base = run_legacy_plan_p6_3(legacy_plan, prompt, p3_policy=p3_policy, require_p3=require_p3)
    continuity = validate_cross_shot_continuity_p6_4(legacy_plan)
    result = copy.deepcopy(base)
    result["pipeline"] = "canonical_director_validation_p6_4_offline"
    result["stages"]["P4_cross_shot_continuity"] = {
        "status": continuity["status"], "issue_count": len(continuity["issues"]),
        "proposal_count": len(continuity["proposals"]), "details": continuity["summary"]}
    result["continuity_diagnostics"] = copy.deepcopy(continuity["issues"])
    result["safe_state_alignment_proposals"] = copy.deepcopy(continuity["proposals"])
    result["status"] = "blocked" if base.get("status") != "pass" or continuity["status"] != "pass" else "pass"
    result["p6_4_policy"] = "unshown cross-zone movement and holder discontinuity block; semantic equivalents create non-mutating exact-copy proposals only"
    return result
