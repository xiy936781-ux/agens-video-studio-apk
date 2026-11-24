"""Stage B: compare the exact legacy merge plan with P5 shadow authorization.

No downloads, FFmpeg, model calls, task writes, URL fetching, or production changes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import phase3_gate
from video_architecture.quality import evaluate_merge_gate, verify_quality_record
from video_architecture.quality.contracts import canonical_sha256

PROTOCOL_VERSION = "stage-b.merge-shadow.v1"


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_output_file(output_dir: Path, value: Any) -> tuple[Path | None, str | None]:
    if not isinstance(value, str) or not value:
        return None, "merged_output_path_missing"
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = output_dir / candidate
    try:
        resolved = candidate.resolve(strict=True)
        base = output_dir.resolve(strict=True)
        if not resolved.is_relative_to(base):
            return None, "merged_output_outside_output_root"
        if candidate.is_symlink() or not resolved.is_file():
            return None, "merged_output_missing_or_unsafe"
        return resolved, None
    except OSError:
        return None, "merged_output_missing_or_unsafe"


def build_stage_b_observation(project_root: str | os.PathLike[str], job_id: str,
                              parent: dict, stage_a: dict, merge_plan: dict,
                              jobs_sha256: str) -> dict:
    root = Path(project_root).resolve()
    data_dir = Path(os.environ.get("AGNES_DATA_DIR", str(root / "data"))).resolve()
    output_dir = Path(os.environ.get("AGNES_OUTPUT_DIR", str(root / "outputs"))).resolve()
    reasons: list[str] = []

    if stage_a.get("job_id") != job_id or stage_a.get("project_id") != "project_" + job_id:
        reasons.append("stage_a_job_or_project_mismatch")
    if stage_a.get("source_jobs_json_sha256") != jobs_sha256:
        reasons.append("jobs_store_changed_since_stage_a")
    if not isinstance(merge_plan, dict) or merge_plan.get("ok") is not True:
        reasons.append("legacy_merge_plan_not_ready")
        plan_items = []
        plan_fingerprint = None
        total_duration = None
    else:
        plan_items = merge_plan.get("items") or []
        plan_fingerprint = merge_plan.get("fingerprint")
        total_duration = merge_plan.get("total_duration")

    canonical_ids = stage_a.get("canonical_segment_ids") or []
    segment_by_index = {}
    for row in parent.get("segments") or []:
        if isinstance(row, dict) and isinstance(row.get("index"), int):
            segment_by_index[row["index"]] = row

    selected = []
    selected_ids = []
    local_hashes: dict[str, str] = {}
    missing_local = []
    mismatches = []
    for order, item in enumerate(plan_items):
        if not isinstance(item, dict):
            reasons.append("invalid_merge_plan_item")
            continue
        index = item.get("seg_index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0 or index >= len(canonical_ids):
            reasons.append("merge_plan_segment_index_out_of_canonical_range")
            continue
        segment_id = canonical_ids[index]
        source = segment_by_index.get(index)
        if not isinstance(source, dict):
            reasons.append("merge_plan_segment_source_missing")
            continue
        expected_source_id = str(source.get("video_id") or source.get("id") or source.get("url") or source.get("video_url") or "")
        if str(item.get("source_id") or "") != expected_source_id:
            reasons.append("merge_plan_source_id_mismatch")
        plan_url = item.get("url")
        parsed_url = urlparse(plan_url if isinstance(plan_url, str) else "")
        source_url = source.get("url") or source.get("video_url")
        source_host = urlparse(source_url).hostname if isinstance(source_url, str) else None
        if (parsed_url.scheme != "https" or not parsed_url.hostname
                or parsed_url.hostname != source_host or plan_url != source_url):
            reasons.append("merge_plan_source_url_mismatch")
        segment_cache = output_dir / "segments" / job_id / ("seg_%02d.mp4" % index)
        safe_source_key = "".join(ch if ch.isalnum() or ch in "_.-" else "_" for ch in expected_source_id)
        proxy_cache = output_dir / "proxy" / (safe_source_key + ".mp4") if safe_source_key else None
        cache_path = None
        cache_origin = None
        # The canonical per-long-job cache is preferred. If absent, accept the
        # existing per-provider-task proxy cache only when its filename key is
        # exactly the source_id already bound to the plan and URL basename.
        candidates = [(segment_cache, "segment_cache")]
        url_basename = Path(parsed_url.path).name
        if proxy_cache is not None and url_basename == safe_source_key + ".mp4":
            candidates.append((proxy_cache, "provider_task_proxy_cache"))
        for candidate, origin in candidates:
            try:
                out_root = output_dir.resolve(strict=True)
                cursor = candidate
                unsafe_parent = False
                while cursor != output_dir and cursor != cursor.parent:
                    if cursor.is_symlink():
                        unsafe_parent = True
                        break
                    cursor = cursor.parent
                resolved = candidate.resolve(strict=True)
                if (unsafe_parent or candidate.is_symlink() or not resolved.is_relative_to(out_root)
                        or not resolved.is_file() or resolved.stat().st_size <= 0):
                    continue
            except OSError:
                continue
            cache_path = resolved
            cache_origin = origin
            break
        cache_hash = None
        cache_size = None
        cache_relative_path = None
        if cache_path is not None:
            cache_hash = _sha_file(cache_path)
            cache_size = cache_path.stat().st_size
            cache_relative_path = str(cache_path.relative_to(output_dir.resolve()))
            local_hashes[segment_id] = cache_hash
        else:
            missing_local.append(segment_id)
        qa_record = (stage_a.get("quality_records") or {}).get(segment_id)
        qa_hash = None
        qa_matches_local = None
        qa_valid = False
        if isinstance(qa_record, dict):
            qa_hash = (qa_record.get("artifact") or {}).get("sha256")
            qa_valid = verify_quality_record(qa_record, project_id=stage_a.get("project_id"),
                                             entity_kind="segment", entity_id=segment_id)
            qa_matches_local = (cache_hash == qa_hash) if cache_hash else None
            if cache_hash and qa_hash != cache_hash:
                mismatches.append(segment_id)
        else:
            qa_matches_local = False
        selected_ids.append(segment_id)
        selected.append({
            "timeline_order": order,
            "segment_index": index,
            "segment_id": segment_id,
            "provider_source_id": expected_source_id,
            "source_url_host": parsed_url.hostname,
            "source_url_scheme": parsed_url.scheme,
            "trim_start_seconds": float(item.get("start", 0)),
            "trim_end_seconds": float(item.get("end", 0)),
            "duration_seconds": float(item.get("duration", 0)),
            "local_cache_present": cache_hash is not None,
            "local_cache_origin": cache_origin,
            "local_cache_path_relative_to_output_root": cache_relative_path,
            "local_cache_size_bytes": cache_size,
            "local_cache_sha256": cache_hash,
            "p5_quality_record_present": isinstance(qa_record, dict),
            "p5_quality_record_valid": qa_valid,
            "p5_artifact_sha256": qa_hash,
            "p5_artifact_matches_local_cache": qa_matches_local,
        })

    if len(selected_ids) != len(plan_items):
        reasons.append("merge_plan_item_identity_incomplete")
    if len(selected_ids) != len(set(selected_ids)):
        reasons.append("duplicate_selected_canonical_segment_id")
    stored_fingerprint = parent.get("merged_edit_sha256")
    fingerprint_matches = bool(plan_fingerprint and stored_fingerprint == plan_fingerprint)
    if not fingerprint_matches:
        reasons.append("current_timeline_fingerprint_differs_from_last_merge")

    legacy_gate_allowed = bool(phase3_gate.merge_gate(parent))
    p5_quality_records = stage_a.get("quality_records") or {}
    p5_gate = evaluate_merge_gate(stage_a.get("project_id"), selected_ids,
                                  {key: value for key, value in p5_quality_records.items()
                                   if key in selected_ids}) if selected_ids else {
                                      "allowed": False, "decision": "pause",
                                      "reasons": [{"reason": "no_selected_timeline_segments"}],
                                      "permit": None}

    merged_path, merged_path_error = _safe_output_file(output_dir, parent.get("merged_file"))
    merged_metadata = {"present": False, "sha256": None, "size_bytes": None,
                       "recorded_size_matches": None, "path_error": merged_path_error}
    if merged_path is not None:
        size = merged_path.stat().st_size
        merged_metadata = {
            "present": True,
            "sha256": _sha_file(merged_path),
            "size_bytes": size,
            "recorded_size_matches": size == parent.get("merged_size"),
            "path_relative_to_output_root": str(merged_path.relative_to(output_dir.resolve())),
            "path_error": None,
        }
        if not merged_metadata["recorded_size_matches"]:
            reasons.append("merged_output_size_mismatch")

    if parent.get("merge_status") == "merged" and not legacy_gate_allowed:
        reasons.append("historical_merge_exists_but_current_legacy_gate_blocks")
    if missing_local:
        reasons.append("selected_segments_missing_local_cache")
    if mismatches:
        reasons.append("p5_artifact_hash_differs_from_local_cache")
    exact_hash_coverage = len(local_hashes) == len(selected_ids) and not mismatches
    if not exact_hash_coverage:
        reasons.append("exact_selected_input_hash_coverage_incomplete")

    core = {
        "protocol_version": PROTOCOL_VERSION,
        "job_id": job_id,
        "project_id": stage_a.get("project_id"),
        "stage_a_observation_id": stage_a.get("observation_id"),
        "source_jobs_json_sha256": jobs_sha256,
        "canonical_project_sha256": stage_a.get("project_sha256"),
        "legacy_merge": {
            "plan_ok": bool(merge_plan.get("ok")) if isinstance(merge_plan, dict) else False,
            "plan_fingerprint": plan_fingerprint,
            "stored_last_merge_fingerprint": stored_fingerprint,
            "current_plan_matches_last_merge": fingerprint_matches,
            "total_duration_seconds": total_duration,
            "selected_segments": selected,
            "selected_canonical_segment_ids": selected_ids,
        },
        "merge_gate_comparison": {
            "historical_merge_status": parent.get("merge_status"),
            "legacy_gate_allows_current_merge": legacy_gate_allowed,
            "p5_gate_allows_current_merge": bool(p5_gate.get("allowed")),
            "same_current_decision": legacy_gate_allowed == bool(p5_gate.get("allowed")),
        },
        "p5_merge": {
            "allowed": bool(p5_gate.get("allowed")),
            "decision": p5_gate.get("decision"),
            "reasons": p5_gate.get("reasons"),
            "permit": p5_gate.get("permit"),
        },
        "input_hash_coverage": {
            "selected_segment_count": len(selected_ids),
            "local_cache_hash_count": len(local_hashes),
            "missing_local_cache_segment_ids": missing_local,
            "p5_vs_local_hash_mismatch_segment_ids": mismatches,
            "complete": exact_hash_coverage,
            "known_local_hashes": local_hashes,
        },
        "existing_merged_output": {
            **merged_metadata,
            "legacy_merge_status": parent.get("merge_status"),
            "recorded_merge_fingerprint": stored_fingerprint,
        },
        "findings": reasons,
        "scope": {
            "production_mutated": False,
            "provider_downloads": 0,
            "provider_submissions": 0,
            "model_calls": 0,
            "ffmpeg_calls": 0,
            "job_store_writes": 0,
            "merge_performed": False,
        },
    }
    return {**core, "observation_id": canonical_sha256(core)[:24],
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat()}


def run_stage_b(project_root: str | os.PathLike[str], job_id: str) -> dict:
    root = Path(project_root).resolve()
    data_dir = Path(os.environ.get("AGNES_DATA_DIR", str(root / "data"))).resolve()
    jobs_path = data_dir / "jobs.json"
    if jobs_path.is_symlink() or not jobs_path.is_file():
        raise RuntimeError("jobs_store_missing_or_unsafe")
    raw = jobs_path.read_bytes()
    jobs = json.loads(raw.decode("utf-8"))
    parent = jobs.get(job_id)
    if not isinstance(parent, dict) or not parent.get("long"):
        raise RuntimeError("long_video_job_not_found")
    stage_a_dir = data_dir / "video_architecture_shadow" / "stage_a"
    stage_a_files = list(stage_a_dir.glob(job_id + "_*.json"))
    if not stage_a_files:
        raise RuntimeError("stage_a_observation_missing")
    candidates = []
    for path in stage_a_files:
        if path.is_symlink() or not path.is_file():
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            candidates.append((str(row.get("observed_at") or ""), path, row))
        except (OSError, ValueError, TypeError):
            continue
    if not candidates:
        raise RuntimeError("stage_a_observation_unreadable")
    _, _, stage_a = max(candidates, key=lambda item: item[0])
    if stage_a.get("source_jobs_json_sha256") != hashlib.sha256(raw).hexdigest():
        raise RuntimeError("jobs_store_changed_since_stage_a")

    # The source helper is pure with respect to job state: it validates timeline
    # and constructs URL/source metadata but performs no downloads or submissions.
    import server
    plan = server.build_timeline_merge_plan(parent)
    observation = build_stage_b_observation(
        root, job_id, parent, stage_a, plan, hashlib.sha256(raw).hexdigest())
    return observation


def write_observation(project_root: str | os.PathLike[str], observation: dict) -> Path:
    root = Path(project_root).resolve()
    data_dir = Path(os.environ.get("AGNES_DATA_DIR", str(root / "data"))).resolve()
    base = data_dir / "video_architecture_shadow"
    stage = base / "stage_b"
    for directory in (base, stage):
        if directory.is_symlink():
            raise RuntimeError("shadow_storage_symlink_not_allowed")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
    name = f"{observation['job_id']}_{observation['observation_id']}.json"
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
