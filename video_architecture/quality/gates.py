"""Pure segment, merge, and final-delivery gates. No media or network side effects."""
from __future__ import annotations

import re
from typing import Any

from .contracts import canonical_sha256, verify_quality_record

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]{0,127}$")


def _valid_order(segment_ids: Any) -> tuple[list[str] | None, str | None]:
    if not isinstance(segment_ids, list) or not segment_ids:
        return None, "expected_segment_ids_missing"
    if any(not isinstance(x, str) or not _ID.fullmatch(x) for x in segment_ids):
        return None, "invalid_stable_segment_id"
    if len(segment_ids) != len(set(segment_ids)):
        return None, "duplicate_stable_segment_id"
    return list(segment_ids), None


def _record_map(records: Any) -> tuple[dict[str, dict] | None, str | None]:
    if isinstance(records, dict):
        rows = records
    elif isinstance(records, list):
        rows = {}
        for row in records:
            if not isinstance(row, dict):
                return None, "invalid_quality_record_collection"
            entity = row.get("entity_ref") or {}
            entity_id = entity.get("id")
            if not isinstance(entity_id, str) or entity_id in rows:
                return None, "missing_or_duplicate_quality_entity"
            rows[entity_id] = row
    else:
        return None, "quality_records_missing"
    return rows, None


def _is_machine_pass(record: Any, project_id: str, segment_id: str) -> tuple[bool, str | None]:
    if not verify_quality_record(record, project_id=project_id,
                                 entity_kind="segment", entity_id=segment_id):
        return False, "missing_or_tampered_quality_record"
    if record.get("status") != "pass":
        return False, "segment_quality_not_pass"
    review = record.get("review") or {}
    if review.get("delivery_blocked") is not False or review.get("human_review_required") is not False:
        return False, "segment_delivery_blocked"
    evidence = record.get("evidence") or {}
    if evidence.get("coverage_ok") is not True or not evidence.get("persisted_frames"):
        return False, "segment_evidence_incomplete"
    manifest = evidence.get("manifest") or {}
    artifact = record.get("artifact") or {}
    if manifest.get("video_sha256") != artifact.get("sha256"):
        return False, "segment_artifact_evidence_mismatch"
    checks = record.get("checks") or {}
    if not checks or any(value != "pass" for value in checks.values()):
        return False, "segment_checks_not_all_pass"
    return True, None


def evaluate_segment_submission_gate(project_id: str, expected_segment_ids: list[str],
                                     records: Any, next_segment_id: str,
                                     continuity_required: bool = False) -> dict:
    """Allow the first segment; later segments require a verified prior-segment QA pass."""
    ids, error = _valid_order(expected_segment_ids)
    if error:
        return {"allowed": False, "decision": "pause", "reason": error}
    if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
        return {"allowed": False, "decision": "pause", "reason": "invalid_project_id"}
    if not isinstance(continuity_required, bool):
        return {"allowed": False, "decision": "pause", "reason": "invalid_continuity_policy"}
    if next_segment_id not in ids:
        return {"allowed": False, "decision": "pause", "reason": "unknown_segment_id"}
    index = ids.index(next_segment_id)
    if index == 0:
        return {"allowed": True, "decision": "allow", "reason": "first_segment"}
    rows, error = _record_map(records)
    if error:
        return {"allowed": False, "decision": "pause", "reason": error}
    previous_id = ids[index - 1]
    ok, reason = _is_machine_pass(rows.get(previous_id), project_id, previous_id)
    if not ok:
        return {"allowed": False, "decision": "pause", "reason": reason,
                "blocked_by_segment_id": previous_id}
    if continuity_required:
        previous_record = rows.get(previous_id) or {}
        previous_end_hash = (previous_record.get("artifact") or {}).get("end_frame_sha256")
        if not isinstance(previous_end_hash, str) or not _SHA256.fullmatch(previous_end_hash):
            return {"allowed": False, "decision": "pause",
                    "reason": "predecessor_end_frame_required_for_continuity",
                    "blocked_by_segment_id": previous_id}
    return {"allowed": True, "decision": "allow",
            "reason": "previous_segment_quality_and_edge_policy_satisfied",
            "previous_segment_id": previous_id,
            "continuity_required": continuity_required}


def evaluate_merge_gate(project_id: str, expected_segment_ids: list[str], records: Any) -> dict:
    """Issue a deterministic merge permit only for complete, ordered, evidence-backed segments."""
    ids, error = _valid_order(expected_segment_ids)
    if error:
        return {"allowed": False, "decision": "pause", "reasons": [error], "permit": None}
    if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
        return {"allowed": False, "decision": "pause", "reasons": ["invalid_project_id"], "permit": None}
    rows, error = _record_map(records)
    if error:
        return {"allowed": False, "decision": "pause", "reasons": [error], "permit": None}
    reasons = []
    artifacts = []
    for index, segment_id in enumerate(ids):
        record = rows.get(segment_id)
        if not isinstance(record, dict):
            reasons.append({"segment_id": segment_id, "reason": "missing_or_tampered_quality_record"})
            continue
        if index == 0:
            if isinstance(record, dict) and record.get("continuity") is not None:
                reasons.append({"segment_id": segment_id, "reason": "first_segment_must_not_have_predecessor"})
                continue
        else:
            previous_id = ids[index - 1]
            continuity = record.get("continuity") if isinstance(record, dict) else None
            if (not isinstance(continuity, dict)
                    or continuity.get("from_segment_id") != previous_id
                    or continuity.get("to_segment_id") != segment_id
                    or not isinstance(continuity.get("required"), bool)):
                reasons.append({"segment_id": segment_id, "reason": "adjacent_continuity_policy_missing"})
                continue
            if continuity["required"] is True:
                previous_record = rows.get(previous_id)
                previous_artifact = (previous_record.get("artifact") or {}) if isinstance(previous_record, dict) else {}
                previous_end_hash = previous_artifact.get("end_frame_sha256")
                if (continuity.get("status") != "pass"
                        or continuity.get("boundary_hash_matches_predecessor") is not True
                        or not isinstance(continuity.get("previous_end_frame_sha256"), str)
                        or not _SHA256.fullmatch(continuity.get("previous_end_frame_sha256"))
                        or continuity.get("previous_end_frame_sha256") != continuity.get("manifest_boundary_sha256")
                        or continuity.get("previous_end_frame_sha256") != previous_end_hash):
                    reasons.append({"segment_id": segment_id, "reason": "adjacent_segment_continuity_unverified"})
                    continue
            elif (continuity.get("status") != "not_required"
                  or continuity.get("previous_end_frame_sha256") is not None
                  or continuity.get("manifest_boundary_sha256") is not None
                  or continuity.get("boundary_hash_matches_predecessor") is not None):
                reasons.append({"segment_id": segment_id, "reason": "invalid_non_continuous_edge_record"})
                continue
        ok, reason = _is_machine_pass(record, project_id, segment_id)
        if not ok:
            reasons.append({"segment_id": segment_id, "reason": reason})
            continue
        artifacts.append({"segment_id": segment_id,
                          "artifact_sha256": record["artifact"]["sha256"],
                          "quality_record_sha256": record["record_sha256"]})
    if reasons:
        return {"allowed": False, "decision": "pause", "reasons": reasons, "permit": None}
    permit_body = {"protocol_version": "1.0", "project_id": project_id,
                   "segment_ids": ids, "segment_artifacts": artifacts}
    permit = dict(permit_body)
    permit["permit_id"] = "merge_" + canonical_sha256(permit_body)[:24]
    permit["permit_sha256"] = canonical_sha256(permit_body)
    return {"allowed": True, "decision": "allow", "reasons": [], "permit": permit}


def evaluate_delivery_gate(project_id: str, expected_segment_ids: list[str], records: Any,
                           merge_result: Any, final_quality_record: Any) -> dict:
    """Require exact merge inputs plus a passing post-merge QA record for release."""
    merge_gate = evaluate_merge_gate(project_id, expected_segment_ids, records)
    if not merge_gate["allowed"]:
        return {"ready": False, "decision": "blocked",
                "reasons": [{"stage": "pre_merge", "details": merge_gate["reasons"]}],
                "certificate": None}
    permit = merge_gate["permit"]
    reasons = []
    if not isinstance(merge_result, dict) or merge_result.get("status") != "succeeded":
        reasons.append("merge_not_succeeded")
    else:
        if merge_result.get("project_id") != project_id:
            reasons.append("merge_project_mismatch")
        expected_inputs = [{"segment_id": x["segment_id"],
                            "artifact_sha256": x["artifact_sha256"]}
                           for x in permit["segment_artifacts"]]
        if merge_result.get("input_segments") != expected_inputs:
            reasons.append("merge_input_order_or_hash_mismatch")
        output = merge_result.get("output") or {}
        output_hash = output.get("sha256")
        if not isinstance(output_hash, str) or not _SHA256.fullmatch(output_hash):
            reasons.append("merged_output_hash_missing")
        if not isinstance(output.get("artifact_id"), str) or not _ID.fullmatch(output["artifact_id"]):
            reasons.append("merged_output_artifact_id_missing")
    if not reasons:
        output = merge_result["output"]
        if not verify_quality_record(final_quality_record, project_id=project_id,
                                     entity_kind="project", entity_id=project_id):
            reasons.append("final_quality_record_missing_or_tampered")
        else:
            if final_quality_record.get("artifact", {}).get("sha256") != output["sha256"]:
                reasons.append("final_quality_artifact_hash_mismatch")
            if final_quality_record.get("status") != "pass":
                reasons.append("final_quality_not_pass")
            review = final_quality_record.get("review") or {}
            evidence = final_quality_record.get("evidence") or {}
            checks = final_quality_record.get("checks") or {}
            if review.get("delivery_blocked") is not False or review.get("human_review_required") is not False:
                reasons.append("final_delivery_blocked")
            if evidence.get("coverage_ok") is not True or not evidence.get("persisted_frames"):
                reasons.append("final_quality_evidence_incomplete")
            if not checks or any(value != "pass" for value in checks.values()):
                reasons.append("final_quality_checks_not_all_pass")
    if reasons:
        return {"ready": False, "decision": "blocked", "reasons": reasons,
                "merge_permit_id": permit["permit_id"], "certificate": None}
    body = {
        "protocol_version": "1.0", "project_id": project_id,
        "merge_permit_id": permit["permit_id"],
        "segment_ids": list(permit["segment_ids"]),
        "segment_artifacts": list(permit["segment_artifacts"]),
        "merged_artifact": dict(merge_result["output"]),
        "final_quality_record_sha256": final_quality_record["record_sha256"],
        "release_decision": "ready",
    }
    certificate = dict(body)
    certificate["certificate_id"] = "delivery_" + canonical_sha256(body)[:24]
    certificate["certificate_sha256"] = canonical_sha256(body)
    return {"ready": True, "decision": "release_ready", "reasons": [],
            "merge_permit_id": permit["permit_id"], "certificate": certificate}
