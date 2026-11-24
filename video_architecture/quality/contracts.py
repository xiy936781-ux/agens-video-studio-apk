"""Evidence-bound, provider-neutral quality records.

This package is a shadow architecture layer. It does not call vision models,
read media files, submit jobs, or change production task state.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "1.0"
STATUSES = {"pass", "review", "fail", "uncertain", "error"}
CHECK_STATUSES = {"pass", "review", "fail", "uncertain"}
REQUIRED_CHECKS = ("action_completion", "camera_motion", "composition",
                   "continuity", "visual_artifacts", "closing_state")
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,180}$")


class QualityProtocolError(ValueError):
    """A quality record is malformed or cannot be safely bound to evidence."""


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _valid_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise QualityProtocolError("invalid_" + field)
    return value


def _valid_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise QualityProtocolError("invalid_" + field)
    return value


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number < 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, 3)


def _manifest_evidence(manifest: Any, artifact_sha256: str,
                       evidence_frames: Any, first_pass_manifest: Any = None,
                       evidence_dir: str | os.PathLike[str] | None = None) -> tuple[bool, list[dict], str | None]:
    """Verify timestamp/hash correspondence separately for every QA pass.

    Two passes may sample the same timestamp and produce byte-identical frames.
    They are still separate evidence records, distinguished by pass_index and
    separate persisted files; never collapse them into a global timestamp/hash set.
    """
    manifests = [x for x in (first_pass_manifest, manifest) if isinstance(x, dict)]
    if not manifests or not isinstance(manifest, dict):
        return False, [], "missing_evidence_manifest"
    if not isinstance(evidence_frames, list):
        return False, [], "persisted_evidence_frames_missing"
    pass_indices = set()
    for row in evidence_frames:
        if not isinstance(row, dict):
            return False, [], "invalid_persisted_evidence_frame"
        pass_index = row.get("pass_index")
        if isinstance(pass_index, bool) or not isinstance(pass_index, int) or pass_index < 1:
            return False, [], "invalid_evidence_pass_index"
        pass_indices.add(pass_index)
    ordered_pass_indices = sorted(pass_indices)
    if len(ordered_pass_indices) != len(manifests):
        return False, [], "persisted_evidence_pass_count_mismatch"

    expected_by_pass: dict[int, set[tuple[float, str]]] = {}
    for pass_index, item in zip(ordered_pass_indices, manifests):
        try:
            source_hash = _valid_hash(item.get("video_sha256"), "manifest_video_sha256")
        except QualityProtocolError:
            return False, [], "invalid_evidence_video_hash"
        if source_hash != artifact_sha256:
            return False, [], "artifact_evidence_hash_mismatch"
        times = item.get("sample_times")
        frame_hashes = item.get("frame_sha256")
        if not isinstance(times, list) or len(times) < 3 or not isinstance(frame_hashes, list):
            return False, [], "incomplete_sample_manifest"
        normalized_times = [_safe_float(x) for x in times]
        if any(x is None for x in normalized_times) or len(set(normalized_times)) != len(normalized_times):
            return False, [], "invalid_sample_timestamps"
        if len(frame_hashes) != len(normalized_times):
            return False, [], "frame_manifest_count_mismatch"
        pass_pairs = set()
        for row in frame_hashes:
            if not isinstance(row, dict):
                return False, [], "invalid_frame_manifest_row"
            ts = _safe_float(row.get("time_seconds"))
            try:
                digest = _valid_hash(row.get("sha256"), "frame_sha256")
            except QualityProtocolError:
                return False, [], "invalid_frame_hash"
            if ts is None or (ts, digest) in pass_pairs:
                return False, [], "invalid_frame_manifest_timestamp"
            pass_pairs.add((ts, digest))
        if {ts for ts, _ in pass_pairs} != set(normalized_times):
            return False, [], "frame_manifest_timestamp_mismatch"
        expected_by_pass[pass_index] = pass_pairs

    expected_count = sum(len(items) for items in expected_by_pass.values())
    if len(evidence_frames) != expected_count:
        return False, [], "persisted_evidence_frames_missing"
    if evidence_dir is None:
        return False, [], "evidence_directory_required"
    root = Path(os.path.abspath(os.fspath(evidence_dir)))
    if root.is_symlink() or not root.is_dir():
        return False, [], "evidence_directory_missing_or_unsafe"
    current = root
    while current != current.parent:
        if current.is_symlink():
            return False, [], "evidence_directory_symlink_not_allowed"
        current = current.parent
    if stat.S_IMODE(root.stat().st_mode) & 0o777 != 0o700:
        return False, [], "evidence_directory_permissions_not_private"
    root_resolved = root.resolve()
    persisted = []
    seen_by_pass = {index: set() for index in ordered_pass_indices}
    names = set()
    for row in evidence_frames:
        ts = _safe_float(row.get("time_seconds"))
        name = row.get("file_name")
        digest = row.get("sha256")
        pass_index = row.get("pass_index")
        if (not isinstance(name, str) or not _SAFE_NAME.fullmatch(name)
                or name in names):
            return False, [], "invalid_persisted_evidence_reference"
        try:
            digest = _valid_hash(digest, "persisted_frame_sha256")
        except QualityProtocolError:
            return False, [], "invalid_persisted_evidence_hash"
        pair = (ts, digest)
        if (ts is None or pass_index not in expected_by_pass
                or pair not in expected_by_pass[pass_index]
                or pair in seen_by_pass[pass_index]):
            return False, [], "persisted_evidence_hash_mismatch"
        frame_path = root / name
        if (frame_path.is_symlink() or not frame_path.is_file()
                or frame_path.resolve().parent != root_resolved):
            return False, [], "persisted_evidence_file_missing_or_unsafe"
        try:
            frame_stat = frame_path.stat()
            if frame_stat.st_size <= 0 or frame_stat.st_size > 512 * 1024:
                return False, [], "persisted_evidence_file_size_invalid"
            if stat.S_IMODE(frame_stat.st_mode) & 0o777 != 0o600:
                return False, [], "persisted_evidence_file_permissions_not_private"
            actual_digest = hashlib.sha256(frame_path.read_bytes()).hexdigest()
        except OSError:
            return False, [], "persisted_evidence_file_unreadable"
        if actual_digest != digest:
            return False, [], "persisted_evidence_file_hash_mismatch"
        seen_by_pass[pass_index].add(pair)
        names.add(name)
        persisted.append({"time_seconds": ts, "sha256": digest,
                          "file_name": name, "pass_index": pass_index})
    if any(seen_by_pass[index] != expected_by_pass[index] for index in ordered_pass_indices):
        return False, [], "persisted_evidence_coverage_mismatch"
    return True, sorted(persisted, key=lambda x: (x["pass_index"], x["time_seconds"])), None


def adapt_legacy_quality_result(project_id: str, entity_id: str, artifact_sha256: str,
                                raw_result: dict, *, entity_kind: str = "segment",
                                previous_segment_id: str | None = None,
                                continuity_required: bool | None = None,
                                artifact_id: str | None = None,
                                artifact_end_frame_sha256: str | None = None,
                                previous_end_frame_sha256: str | None = None,
                                evidence_dir: str | os.PathLike[str] | None = None) -> dict:
    """Normalize the existing evidence-first QA output into a stable record.

    `entity_id` is a stable canonical ID, never a list index or shot_number.
    Cross-segment end-frame evidence is required only when the canonical project
    explicitly marks the transition as continuity-required. Hard cuts and other
    non-continuous edits remain valid without an end-frame chain.
    """
    project_id = _valid_id(project_id, "project_id")
    entity_id = _valid_id(entity_id, "entity_id")
    artifact_sha256 = _valid_hash(artifact_sha256, "artifact_sha256")
    if entity_kind not in ("segment", "project"):
        raise QualityProtocolError("invalid_entity_kind")
    if entity_kind == "project" and (previous_segment_id is not None or continuity_required is True):
        raise QualityProtocolError("project_quality_cannot_have_previous_segment")
    if continuity_required is None:
        continuity_required = previous_segment_id is not None
    if not isinstance(continuity_required, bool):
        raise QualityProtocolError("continuity_required_must_be_boolean")
    if continuity_required and previous_segment_id is None:
        raise QualityProtocolError("continuity_required_but_predecessor_missing")
    if previous_segment_id is not None:
        previous_segment_id = _valid_id(previous_segment_id, "previous_segment_id")
        if entity_kind != "segment" or previous_segment_id == entity_id:
            raise QualityProtocolError("invalid_previous_segment_reference")
    if artifact_id is not None:
        artifact_id = _valid_id(artifact_id, "artifact_id")
    if artifact_end_frame_sha256 is not None:
        artifact_end_frame_sha256 = _valid_hash(artifact_end_frame_sha256, "artifact_end_frame_sha256")
    if previous_end_frame_sha256 is not None:
        previous_end_frame_sha256 = _valid_hash(previous_end_frame_sha256, "previous_end_frame_sha256")
    if previous_segment_id is None and previous_end_frame_sha256 is not None:
        raise QualityProtocolError("unexpected_previous_end_frame_without_predecessor")
    if not continuity_required and previous_end_frame_sha256 is not None:
        raise QualityProtocolError("unexpected_previous_end_frame_when_continuity_not_required")
    if not isinstance(raw_result, dict):
        raise QualityProtocolError("legacy_quality_result_must_be_object")

    raw_status = raw_result.get("status")
    status = raw_status if raw_status in STATUSES else "uncertain"
    checks = raw_result.get("checks")
    if not isinstance(checks, dict) or not checks:
        checks = {}
    normalized_checks = {}
    for key, value in checks.items():
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key):
            continue
        normalized_checks[key] = value if value in CHECK_STATUSES else "uncertain"
    for required_check in REQUIRED_CHECKS:
        normalized_checks.setdefault(required_check, "uncertain")
    if any(normalized_checks.get(key) != "pass" for key in REQUIRED_CHECKS):
        if status == "pass":
            status = "uncertain"

    manifest = raw_result.get("evidence_manifest")
    first_pass_manifest = raw_result.get("first_pass_evidence_manifest")
    evidence_ok, persisted_frames, evidence_error = _manifest_evidence(
        manifest, artifact_sha256, raw_result.get("evidence_frames"), first_pass_manifest,
        evidence_dir=evidence_dir)
    # A provider/model saying "pass" is not enough: the source bytes, all sample
    # hashes, persisted evidence files, and QA checks must agree.
    if status == "pass":
        if not evidence_ok or raw_result.get("evidence_coverage_ok") is not True:
            status = "uncertain"
        elif raw_result.get("delivery_blocked") is not False:
            status = "uncertain"
        elif raw_result.get("human_review_required") is not False:
            status = "uncertain"
        elif any(value != "pass" for value in normalized_checks.values()):
            status = "uncertain"

    continuity = None
    if previous_segment_id is not None:
        manifest_previous_hash = None
        if isinstance(manifest, dict):
            manifest_previous_hash = manifest.get("previous_segment_end_frame_sha256")
        if manifest_previous_hash is not None:
            try:
                manifest_previous_hash = _valid_hash(manifest_previous_hash, "previous_segment_end_frame_sha256")
            except QualityProtocolError:
                manifest_previous_hash = None
        continuity_status = normalized_checks.get("continuity", "uncertain")
        if continuity_required:
            boundary_matches = (manifest_previous_hash is not None
                                and manifest_previous_hash == previous_end_frame_sha256)
            continuity = {
                "required": True,
                "from_segment_id": previous_segment_id,
                "to_segment_id": entity_id,
                "status": continuity_status if continuity_status in CHECK_STATUSES else "uncertain",
                "previous_end_frame_sha256": previous_end_frame_sha256,
                "manifest_boundary_sha256": manifest_previous_hash,
                "boundary_hash_matches_predecessor": boundary_matches,
            }
            if status == "pass" and (continuity["status"] != "pass" or not boundary_matches):
                status = "uncertain"
        else:
            continuity = {
                "required": False,
                "from_segment_id": previous_segment_id,
                "to_segment_id": entity_id,
                "status": "not_required",
                "previous_end_frame_sha256": None,
                "manifest_boundary_sha256": None,
                "boundary_hash_matches_predecessor": None,
            }
            if manifest_previous_hash is not None and status == "pass":
                status = "uncertain"
    elif isinstance(manifest, dict) and manifest.get("previous_segment_end_frame_sha256") is not None:
        if status == "pass":
            status = "uncertain"

    issues = []
    for row in (raw_result.get("issues") or [])[:64]:
        if not isinstance(row, dict):
            continue
        check = row.get("check")
        if check not in normalized_checks:
            continue
        times = []
        for value in row.get("evidence_times") or []:
            ts = _safe_float(value)
            if ts is not None and isinstance(manifest, dict) and ts in {
                    _safe_float(x) for x in manifest.get("sample_times", [])} and ts not in times:
                times.append(ts)
        observation = str(row.get("observation") or "").strip()[:600]
        if not times or not observation:
            continue
        severity = row.get("severity") if row.get("severity") in ("minor", "major", "critical") else "uncertain"
        issue_identity = {"project_id": project_id, "entity_kind": entity_kind,
                          "entity_id": entity_id, "check": check,
                          "evidence_times": sorted(times), "observation": observation}
        issues.append({"issue_id": "qai_" + canonical_sha256(issue_identity)[:24],
                       "entity_ref": {"kind": entity_kind, "id": entity_id},
                       "field_path": f"{entity_kind}:{entity_id}.{check}",
                       "check": check, "severity": severity,
                       "observation": observation, "evidence_times": sorted(times),
                       "repairability": row.get("repairability") if row.get("repairability") in
                           ("repairable", "not_repairable", "uncertain") else "uncertain"})

    record = {
        "protocol_version": PROTOCOL_VERSION,
        "project_id": project_id,
        "entity_ref": {"kind": entity_kind, "id": entity_id},
        "artifact": {"artifact_id": artifact_id, "sha256": artifact_sha256,
                     "end_frame_sha256": artifact_end_frame_sha256},
        "status": status,
        "checks": normalized_checks,
        "issues": issues,
        "evidence": {
            "coverage_ok": evidence_ok and raw_result.get("evidence_coverage_ok") is True,
            "manifest": manifest if isinstance(manifest, dict) else None,
            "first_pass_manifest": first_pass_manifest if isinstance(first_pass_manifest, dict) else None,
            "store_ref": str(Path(os.path.abspath(os.fspath(evidence_dir))).resolve()) if evidence_ok else None,
            "persisted_frames": persisted_frames,
            "error": evidence_error,
        },
        "continuity": continuity,
        "review": {
            "review_passes": raw_result.get("review_passes") if isinstance(raw_result.get("review_passes"), int) else None,
            "reviewer_model": str(raw_result.get("model") or "")[:160],
            "human_review_required": status != "pass",
            "delivery_blocked": status != "pass",
        },
    }
    record["record_sha256"] = canonical_sha256(record)
    return record


def verify_quality_record(record: Any, *, project_id: str | None = None,
                          entity_kind: str | None = None, entity_id: str | None = None) -> bool:
    if not isinstance(record, dict) or record.get("protocol_version") != PROTOCOL_VERSION:
        return False
    digest = record.get("record_sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        return False
    payload = dict(record)
    payload.pop("record_sha256", None)
    try:
        if canonical_sha256(payload) != digest:
            return False
        if project_id is not None and record.get("project_id") != project_id:
            return False
        entity = record.get("entity_ref") or {}
        if entity_kind is not None and entity.get("kind") != entity_kind:
            return False
        if entity_id is not None and entity.get("id") != entity_id:
            return False
        artifact = record.get("artifact") or {}
        artifact_hash = _valid_hash(artifact.get("sha256"), "artifact_sha256")
        if artifact.get("end_frame_sha256") is not None:
            _valid_hash(artifact.get("end_frame_sha256"), "artifact_end_frame_sha256")
        if record.get("status") == "pass":
            continuity = record.get("continuity")
            if continuity is not None:
                entity = record.get("entity_ref") or {}
                if (not isinstance(continuity, dict)
                        or continuity.get("to_segment_id") != entity.get("id")
                        or not isinstance(continuity.get("from_segment_id"), str)):
                    return False
                if continuity.get("required") is True:
                    if (continuity.get("boundary_hash_matches_predecessor") is not True
                            or continuity.get("status") != "pass"
                            or continuity.get("previous_end_frame_sha256") != continuity.get("manifest_boundary_sha256")):
                        return False
                    _valid_hash(continuity.get("previous_end_frame_sha256"), "previous_end_frame_sha256")
                elif continuity.get("required") is False:
                    if (continuity.get("status") != "not_required"
                            or continuity.get("previous_end_frame_sha256") is not None
                            or continuity.get("manifest_boundary_sha256") is not None
                            or continuity.get("boundary_hash_matches_predecessor") is not None):
                        return False
                else:
                    return False
            evidence = record.get("evidence") or {}
            if evidence.get("coverage_ok") is not True:
                return False
            intact, _, _ = _manifest_evidence(
                evidence.get("manifest"), artifact_hash,
                evidence.get("persisted_frames"), evidence.get("first_pass_manifest"),
                evidence_dir=evidence.get("store_ref"))
            if not intact:
                return False
    except (QualityProtocolError, TypeError, ValueError, OSError):
        return False
    return True
