"""Stage A: observe existing production QA evidence without changing live jobs.

Reads jobs.json, cached segment files, existing QA manifests and persisted evidence.
Writes only under data/video_architecture_shadow/stage_a/.
No model calls, provider submissions, FFmpeg, task-state edits, or server imports.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import stat
import time
import re
from urllib.parse import urlparse
from pathlib import Path
from typing import Any

import phase3_gate
import video_continuity
from video_architecture.compat.legacy_plan import legacy_plan_to_project
from video_architecture.quality import (
    adapt_legacy_quality_result,
    evaluate_merge_gate,
    evaluate_segment_submission_gate,
    verify_quality_record,
)
from video_architecture.quality.contracts import canonical_sha256

PROTOCOL_VERSION = "stage-a.shadow.v1"


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_jobs(data_dir: Path) -> tuple[dict, str]:
    path = data_dir / "jobs.json"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("jobs_store_missing_or_unsafe")
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _segment_cache_path(output_dir: Path, job_id: str, segment: dict) -> Path | None:
    """Find a local segment cache, including an exact task-ID proxy cache."""
    canonical = output_dir / "segments" / job_id / ("seg_%02d.mp4" % int(segment.get("index", -1)))
    candidates = [canonical]
    video_id = str(segment.get("video_id") or "")
    source_url = str(segment.get("url") or segment.get("video_url") or "")
    parsed = urlparse(source_url)
    if (re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", video_id)
            and parsed.scheme == "https"
            and parsed.path.rsplit("/", 1)[-1] == video_id + ".mp4"):
        candidates.append(output_dir / "proxy" / (video_id + ".mp4"))
    try:
        root = output_dir.resolve(strict=True)
    except OSError:
        return None
    for candidate in candidates:
        try:
            cursor = candidate
            unsafe_parent = False
            while cursor != output_dir and cursor != cursor.parent:
                if cursor.is_symlink():
                    unsafe_parent = True
                    break
                cursor = cursor.parent
            resolved = candidate.resolve(strict=True)
            if (unsafe_parent or candidate.is_symlink() or not resolved.is_relative_to(root)
                    or not resolved.is_file() or resolved.stat().st_size <= 0):
                continue
            return resolved
        except OSError:
            continue
    return None


def _canonical_project(parent: dict, job_id: str) -> dict:
    created = parent.get("created_at")
    if isinstance(created, bool) or not isinstance(created, (int, float)):
        raise RuntimeError("legacy_created_at_missing")
    created_at = dt.datetime.fromtimestamp(float(created), dt.timezone.utc).isoformat()
    project = legacy_plan_to_project(
        parent.get("storyboard") or {}, project_id="project_" + job_id,
        created_at=created_at, created_by="stage_a_shadow_observer")
    shots = [shot for seq in project["sequences"]
             for scene in seq["scenes"] for shot in scene["shots"]]
    continuity_enabled = bool((parent.get("continuity") or {}).get("enabled"))
    for index, shot in enumerate(shots):
        continuity = shot.get("continuity")
        if not isinstance(continuity, dict):
            continuity = {}
        continuity["required_from_previous"] = bool(index > 0 and continuity_enabled)
        continuity["policy_source"] = "legacy_parent.continuity.enabled"
        shot["continuity"] = continuity
    return project


def _frame_reference_hash(data_dir: Path, metadata: Any) -> tuple[str | None, str | None]:
    if not isinstance(metadata, dict):
        return None, "frame_reference_missing"
    try:
        video_continuity.load_frame_data_uri(data_dir, metadata)
        return str(metadata.get("sha256")), None
    except Exception as exc:
        return None, "frame_reference_invalid:" + type(exc).__name__


def observe_job(project_root: str | os.PathLike[str], job_id: str) -> dict:
    root = Path(project_root).resolve()
    data_dir = Path(os.environ.get("AGNES_DATA_DIR", str(root / "data"))).resolve()
    output_dir = Path(os.environ.get("AGNES_OUTPUT_DIR", str(root / "outputs"))).resolve()
    jobs, jobs_sha256 = _load_jobs(data_dir)
    parent = jobs.get(job_id)
    if not isinstance(parent, dict) or not parent.get("long"):
        raise RuntimeError("long_video_job_not_found")
    project = _canonical_project(parent, job_id)
    project_id = project["project_id"]
    project_sha256 = canonical_sha256(project)
    shots = [shot for seq in project["sequences"]
             for scene in seq["scenes"] for shot in scene["shots"]]
    shot_by_number = {
        (shot.get("extensions") or {}).get("legacy_shot_number"): shot
        for shot in shots
    }
    segments = parent.get("segments") if isinstance(parent.get("segments"), list) else []
    qa_rows = ((parent.get("director_quality") or {}).get("segments") or {})
    continuity_enabled = bool((parent.get("continuity") or {}).get("enabled"))
    records: dict[str, dict] = {}
    segment_rows = []

    for segment in sorted(segments, key=lambda row: int(row.get("index", -1))):
        index = int(segment.get("index", -1))
        shot_number = index + 1
        shot = shot_by_number.get(shot_number)
        segment_id = shot.get("id") if isinstance(shot, dict) else None
        if not isinstance(segment_id, str):
            segment_rows.append({"segment_index": index, "status": "insufficient_evidence",
                                 "reason": "canonical_shot_identity_unavailable"})
            continue
        legacy = qa_rows.get(str(index)) if isinstance(qa_rows, dict) else None
        if not isinstance(legacy, dict) or legacy.get("status") in (None, "queued", "running"):
            segment_rows.append({
                "segment_index": index, "segment_id": segment_id,
                "segment_state": segment.get("status"),
                "legacy_qa_status": (legacy or {}).get("status") if isinstance(legacy, dict) else None,
                "p5_status": "insufficient_evidence",
                "reason": "no_completed_qa_record",
                "evidence_verified": False,
                "legacy_submission_gate": phase3_gate.segment_gate(parent, index),
                "p5_submission_gate": None,
            })
            continue

        cache_path = _segment_cache_path(output_dir, job_id, segment)
        evidence_dir = data_dir / "director_quality_evidence" / job_id / ("seg_%02d" % index)
        if (segment.get("status") != "succeeded" or cache_path is None
                or evidence_dir.is_symlink() or not evidence_dir.is_dir()):
            segment_rows.append({
                "segment_index": index, "segment_id": segment_id,
                "segment_state": segment.get("status"), "legacy_qa_status": legacy.get("status"),
                "p5_status": "insufficient_evidence",
                "reason": "completed_video_cache_or_evidence_directory_missing",
                "evidence_verified": False,
                "legacy_submission_gate": phase3_gate.segment_gate(parent, index),
                "p5_submission_gate": None,
            })
            continue

        artifact_sha256 = _sha_file(cache_path)
        incoming_required = index > 0 and continuity_enabled
        previous_segment_id = shots[index - 1]["id"] if index > 0 and index - 1 < len(shots) else None
        incoming_hash = None
        incoming_error = None
        if incoming_required:
            previous_segment = segments[index - 1] if index - 1 < len(segments) else {}
            incoming_hash, incoming_error = _frame_reference_hash(
                data_dir, previous_segment.get("end_frame_reference"))
            if segment.get("continuity_frame_sha256") != incoming_hash:
                incoming_error = "continuity_frame_reference_mismatch"
            manifest_hash = (legacy.get("evidence_manifest") or {}).get(
                "previous_segment_end_frame_sha256")
            if manifest_hash != incoming_hash:
                incoming_error = "qa_manifest_boundary_hash_mismatch"

        outgoing_hash = None
        outgoing_error = None
        outgoing_required = index < len(segments) - 1 and continuity_enabled
        if outgoing_required:
            outgoing_hash, outgoing_error = _frame_reference_hash(
                data_dir, segment.get("end_frame_reference"))

        try:
            record = adapt_legacy_quality_result(
                project_id, segment_id, artifact_sha256, legacy,
                previous_segment_id=previous_segment_id,
                continuity_required=incoming_required,
                artifact_end_frame_sha256=outgoing_hash,
                previous_end_frame_sha256=incoming_hash,
                evidence_dir=evidence_dir,
            )
            if incoming_error and record.get("status") == "pass":
                # A boundary failure is never silently upgraded by the QA model.
                record["status"] = "uncertain"
                record["review"]["human_review_required"] = True
                record["review"]["delivery_blocked"] = True
                record["record_sha256"] = canonical_sha256(
                    {k: v for k, v in record.items() if k != "record_sha256"})
            record_ok = verify_quality_record(record)
            if not record_ok:
                raise RuntimeError("canonical_quality_record_failed_self_verification")
            records[segment_id] = record
            segment_rows.append({
                "segment_index": index, "segment_id": segment_id,
                "segment_state": segment.get("status"),
                "legacy_qa_status": legacy.get("status"),
                "legacy_checks": legacy.get("checks"),
                "p5_status": record["status"],
                "p5_checks": record["checks"],
                "evidence_verified": bool(record["evidence"].get("coverage_ok")),
                "evidence_frame_files_integrity_verified": (
                    record["evidence"].get("error") is None
                    and len(record["evidence"].get("persisted_frames") or []) > 0),
                "legacy_evidence_coverage_reported": legacy.get("evidence_coverage_ok"),
                "evidence_error": record["evidence"].get("error"),
                "evidence_frame_count": len(record["evidence"].get("persisted_frames") or []),
                "artifact_sha256": artifact_sha256,
                "end_frame_sha256": outgoing_hash,
                "incoming_continuity_required": incoming_required,
                "incoming_continuity_error": incoming_error,
                "outgoing_continuity_required": outgoing_required,
                "outgoing_continuity_error": outgoing_error,
                "quality_record_sha256": record["record_sha256"],
                "legacy_submission_gate": phase3_gate.segment_gate(parent, index),
            })
        except Exception as exc:
            segment_rows.append({
                "segment_index": index, "segment_id": segment_id,
                "segment_state": segment.get("status"), "legacy_qa_status": legacy.get("status"),
                "p5_status": "insufficient_evidence", "reason": "p5_adapter_error:" + type(exc).__name__,
                "evidence_verified": False,
                "legacy_submission_gate": phase3_gate.segment_gate(parent, index),
            })

    ordered_ids = [shot["id"] for shot in shots]
    submission_comparisons = []
    for index, segment_id in enumerate(ordered_ids):
        required = index > 0 and continuity_enabled
        p5_gate = evaluate_segment_submission_gate(
            project_id, ordered_ids, records, segment_id, continuity_required=required)
        old_gate = phase3_gate.segment_gate(parent, index)
        submission_comparisons.append({
            "segment_index": index, "segment_id": segment_id,
            "legacy_decision": old_gate,
            "p5_decision": p5_gate["decision"],
            "p5_reason": p5_gate.get("reason"),
            "same_decision": (old_gate == ("allow" if p5_gate["allowed"] else
                                  "pause_quality_gate" if p5_gate["reason"] == "segment_quality_not_pass" else
                                  "wait_for_previous_quality" if p5_gate["reason"] == "segment_evidence_incomplete" else
                                  "wait_for_previous_segment" if p5_gate["reason"] == "unknown_segment_id" else
                                  "pause_quality_gate")),
        })

    legacy_merge_allowed = bool(phase3_gate.merge_gate(parent))
    p5_merge = evaluate_merge_gate(project_id, ordered_ids, records)
    record_hashes = {key: row["record_sha256"] for key, row in records.items()}
    core = {
        "protocol_version": PROTOCOL_VERSION,
        "job_id": job_id,
        "project_id": project_id,
        "project_sha256": project_sha256,
        "source_jobs_json_sha256": jobs_sha256,
        "workbench_model": parent.get("model"),
        "project_duration_seconds": project.get("duration_seconds"),
        "canonical_segment_ids": ordered_ids,
        "observed_segment_count": len(segment_rows),
        "eligible_quality_record_count": len(records),
        "segments": segment_rows,
        "quality_records": records,
        "submission_gate_comparison": submission_comparisons,
        "merge_gate_comparison": {
            "legacy_allowed": legacy_merge_allowed,
            "p5_allowed": p5_merge["allowed"],
            "p5_decision": p5_merge["decision"],
            "p5_reasons": p5_merge["reasons"],
            "same_decision": legacy_merge_allowed == p5_merge["allowed"],
        },
        "record_hashes": record_hashes,
        "inventory": {
            "total_job_records": len(jobs),
            "long_video_job_count": sum(1 for row in jobs.values()
                                         if isinstance(row, dict) and row.get("long")),
            "long_video_jobs_with_evidence_directories": sorted(
                jid for jid, row in jobs.items()
                if isinstance(row, dict) and row.get("long")
                and (data_dir / "director_quality_evidence" / jid).is_dir()),
            "historical_long_jobs_without_evidence_directories": sorted(
                jid for jid, row in jobs.items()
                if isinstance(row, dict) and row.get("long")
                and not (data_dir / "director_quality_evidence" / jid).is_dir()),
        },
        "scope": {
            "production_mutated": False,
            "real_model_calls": 0,
            "provider_submissions": 0,
            "ffmpeg_calls": 0,
            "user_visible_task_state_changed": False,
            "continuity_policy_source": "legacy parent-level continuity.enabled",
        },
    }
    observation_id = canonical_sha256(core)[:24]
    return {**core, "observation_id": observation_id,
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat()}


def write_observation(project_root: str | os.PathLike[str], observation: dict) -> Path:
    root = Path(project_root).resolve()
    data_dir = Path(os.environ.get("AGNES_DATA_DIR", str(root / "data"))).resolve()
    base = data_dir / "video_architecture_shadow"
    stage = base / "stage_a"
    for directory in (base, stage):
        if directory.is_symlink():
            raise RuntimeError("shadow_storage_symlink_not_allowed")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
    job_id = observation["job_id"]
    name = f"{job_id}_{observation['observation_id']}.json"
    target = stage / name
    payload = (json.dumps(observation, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    if target.exists():
        if target.is_symlink() or not target.is_file():
            raise RuntimeError("existing_shadow_observation_conflict")
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
            existing_core = dict(existing)
            proposed_core = dict(observation)
            existing_core.pop("observed_at", None)
            proposed_core.pop("observed_at", None)
            same_core = (existing.get("observation_id") == observation.get("observation_id")
                         and canonical_sha256(existing_core) == canonical_sha256(proposed_core))
        except (OSError, ValueError, TypeError):
            same_core = False
        if not same_core:
            raise RuntimeError("existing_shadow_observation_conflict")
        return target
    temp = stage / (name + ".tmp")
    if temp.exists() or temp.is_symlink():
        raise RuntimeError("shadow_temp_file_already_exists")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        temp.replace(target)
        os.chmod(target, 0o600)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return target
