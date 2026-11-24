"""Offline P6.5 wrapper. It diagnoses with P6.4 and emits proposals only."""
from __future__ import annotations
import copy
from offline_pipeline_p6_4 import run_legacy_plan_p6_4
from repair_plan_builder_p6_5 import build_repair_plans_p6_5, validate_repair_package_p6_5

def run_legacy_plan_p6_5(legacy_plan, prompt="", *, task_id=None, source_file_sha256=None, p3_policy=None, require_p3=False):
    baseline = run_legacy_plan_p6_4(legacy_plan, prompt, p3_policy=p3_policy, require_p3=require_p3)
    package = build_repair_plans_p6_5(legacy_plan, {
        "issues": copy.deepcopy(baseline.get("continuity_diagnostics", [])),
        "proposals": copy.deepcopy(baseline.get("safe_state_alignment_proposals", []))
    }, task_id=task_id, source_file_sha256=source_file_sha256)
    audit = validate_repair_package_p6_5(package, legacy_plan, source_file_sha256=source_file_sha256)
    out = copy.deepcopy(baseline)
    out["pipeline"] = "canonical_director_validation_p6_5_offline"
    out["repair_plan_package"] = package
    out["repair_plan_validation"] = audit
    out["p6_5_policy"] = "field-scoped evidence-bound proposals only; no automatic patch application, no production writes"
    return out
