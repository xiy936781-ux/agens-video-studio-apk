"""Offline-first P7 pipeline: normalize -> validate -> compile -> validate."""
from __future__ import annotations
import copy
from .ir import adapt_legacy_plan, stable_fingerprint
from .validate import validate_ir
from .compiler import compile_ir, compile_plan

def run_p7(source_plan: dict) -> dict:
    before = stable_fingerprint(source_plan)
    ir = adapt_legacy_plan(source_plan)
    pre_issues = validate_ir(ir)
    compiled = compile_ir(ir)
    compiled_ir = adapt_legacy_plan(compiled)
    post_issues = validate_ir(compiled_ir)
    after = stable_fingerprint(source_plan)
    issues = post_issues
    return {
        "candidate": "P7",
        "status": "ready_for_independent_review" if not issues else "blocked",
        "ir_version": ir["ir_version"],
        "project_id": ir["project_id"],
        "source_unchanged": before == after,
        "source_fingerprint_before": before,
        "source_fingerprint_after": after,
        "initial_issue_count": len(pre_issues),
        "final_issue_count": len(post_issues),
        "initial_issues": pre_issues,
        "issues": issues,
        "compiled_plan": compiled,
        "provider_calls": 0,
        "vision_calls": 0,
        "video_calls": 0,
        "persistent_writes": 0,
        "repair_calls": 0,
        "five_review_calls": 0,
    }
