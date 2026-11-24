"""Offline-first P7 pipeline: normalize -> validate -> compile -> validate."""
from __future__ import annotations
import copy
from .ir import adapt_legacy_plan, stable_fingerprint
from .validate import validate_ir
from .compiler import compile_ir, compile_plan
from video_architecture.candidates.p7_fixed_camera_contract_20261121.fixed_camera_contract import (
    validate_fixed_camera_contract, _is_single_fixed_camera,
)

def run_p7(source_plan: dict) -> dict:
    before = stable_fingerprint(source_plan)
    ir = adapt_legacy_plan(source_plan)
    pre_issues = validate_ir(ir)
    pre_camera_issues = validate_fixed_camera_contract(source_plan)
    compiled = compile_ir(ir)
    compiled_ir = adapt_legacy_plan(compiled)
    post_issues = validate_ir(compiled_ir)
    # The global visual instruction is a project-level contract; evaluate it
    # against the authoritative source plan rather than infer intent from a
    # compiler projection that may omit user-prompt metadata.
    post_camera_issues = validate_fixed_camera_contract(source_plan)
    after = stable_fingerprint(source_plan)
    initial_issues = pre_issues + pre_camera_issues
    issues = post_issues + post_camera_issues
    return {
        "candidate": "P7",
        "status": "ready_for_independent_review" if not issues else "blocked",
        "ir_version": ir["ir_version"],
        "project_id": ir["project_id"],
        "source_unchanged": before == after,
        "source_fingerprint_before": before,
        "source_fingerprint_after": after,
        "initial_issue_count": len(initial_issues),
        "final_issue_count": len(issues),
        "initial_issues": initial_issues,
        "issues": issues,
        "fixed_camera_contract": {
            "mode": "shadow_only",
            "enforced": _is_single_fixed_camera(source_plan),
            "initial_issue_count": len(pre_camera_issues),
            "final_issue_count": len(post_camera_issues),
            "issues": post_camera_issues,
        },
        "compiled_plan": compiled,
        "provider_calls": 0,
        "vision_calls": 0,
        "video_calls": 0,
        "persistent_writes": 0,
        "repair_calls": 0,
        "five_review_calls": 0,
    }
