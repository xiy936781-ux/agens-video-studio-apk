"""Production outbox bridge for the explicitly gated Stage C canary.

The parent job remains the source of truth. Its outbox intent is saved in the
same jobs.json transaction as the parent. This module never performs network IO.
"""
from __future__ import annotations

import copy
import hashlib
import time
from typing import Any

from .contracts import GenerationRequest, ExecutionError

SCHEMA_VERSION = 1
ENGINE = "p4"


def canonical_segment_id(index: int) -> str:
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ExecutionError("invalid_segment_index")
    return "shot_%04d" % (index + 1)


def make_outbox_entry(parent_id: str, model_id: str, prompt: str,
                      duration_seconds: float, index: int = 0) -> dict:
    """Create stable, non-secret request intent for an atomic parent-job save."""
    segment_id = canonical_segment_id(index)
    project_id = "project_" + str(parent_id)
    identity = "|".join((str(parent_id), segment_id, str(model_id),
                         str(prompt), str(float(duration_seconds)), ENGINE, "stage-c-v1"))
    request_id = "req_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    request = GenerationRequest(
        request_id=request_id,
        project_id=project_id,
        segment_id=segment_id,
        model_id=model_id,
        prompt=prompt,
        input_mode="text",
        workflow_kind="long_video_segment",
        duration_seconds=float(duration_seconds),
        output_size="720P" if model_id == "agnes-video-2.5-flash" else "1080P",
    ).validate()
    return {
        "schema_version": SCHEMA_VERSION,
        "segment_index": index,
        "segment_id": segment_id,
        "request_id": request_id,
        "request_fingerprint": request.fingerprint(),
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "model_id": model_id,
        "duration_seconds": float(duration_seconds),
        "input_mode": "text",
        "state": "prepared",
        "queue_task_id": None,
        "created_at": None,
        "updated_at": None,
    }


def build_request(parent: dict[str, Any], entry: dict[str, Any]) -> GenerationRequest:
    """Rebuild and fully verify the immutable one-segment canary request."""
    if not isinstance(parent, dict) or not isinstance(entry, dict):
        raise ExecutionError("invalid_outbox_request")
    execution = parent.get("execution_v2") or {}
    if execution.get("engine") != ENGINE:
        raise ExecutionError("project_not_owned_by_p4")
    if len(parent.get("segments") or []) != 1:
        raise ExecutionError("p4_canary_requires_exactly_one_segment")
    outbox = (execution.get("outbox") or {}).get("entries")
    if not isinstance(outbox, list) or len(outbox) != 1:
        raise ExecutionError("p4_canary_requires_exactly_one_outbox_entry")
    index = entry.get("segment_index")
    if index != 0:
        raise ExecutionError("p4_canary_segment_index_must_be_zero")
    segment = next((row for row in parent.get("segments", [])
                    if isinstance(row, dict) and row.get("index") == index), None)
    if segment is None:
        raise ExecutionError("outbox_segment_missing")
    prompt = segment.get("generation_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ExecutionError("outbox_prompt_missing")
    try:
        duration = float(entry.get("duration_seconds"))
    except (TypeError, ValueError):
        raise ExecutionError("outbox_duration_invalid") from None
    if duration < 4 or duration > 12 or float(parent.get("segment_seconds") or 0) != duration:
        raise ExecutionError("outbox_duration_or_parent_segment_mismatch")
    model_id = str(entry.get("model_id") or "")
    expected = make_outbox_entry(str(parent.get("id") or ""), model_id, prompt, duration, index)
    for key in ("schema_version", "segment_index", "segment_id", "request_id",
                "request_fingerprint", "prompt_sha256", "model_id",
                "duration_seconds", "input_mode"):
        if entry.get(key) != expected.get(key):
            raise ExecutionError("outbox_immutable_field_mismatch:" + key)
    request = GenerationRequest(
        request_id=expected["request_id"],
        project_id="project_" + str(parent.get("id") or ""),
        segment_id=expected["segment_id"],
        model_id=expected["model_id"],
        prompt=prompt,
        input_mode="text",
        workflow_kind="long_video_segment",
        duration_seconds=duration,
        output_size="720P" if model_id == "agnes-video-2.5-flash" else "1080P",
    ).validate()
    if request.fingerprint() != entry.get("request_fingerprint"):
        raise ExecutionError("outbox_request_fingerprint_mismatch")
    if hashlib.sha256(prompt.encode("utf-8")).hexdigest() != entry.get("prompt_sha256"):
        raise ExecutionError("outbox_prompt_hash_mismatch")
    return request


def reconcile_enqueue(parent: dict[str, Any], queue, owner_token: str,
                      now: float | None = None) -> tuple[dict, list[dict]]:
    """Idempotently enqueue any prepared outbox entries; caller persists parent.

    Crash after queue write but before parent save is safe: replaying the exact
    request returns the same local queue task by the owner/project/shot key.
    """
    if not isinstance(parent, dict):
        raise ExecutionError("invalid_parent_job")
    updated = copy.deepcopy(parent)
    execution = updated.get("execution_v2")
    if not isinstance(execution, dict) or execution.get("engine") != ENGINE:
        raise ExecutionError("project_not_owned_by_p4")
    if execution.get("provider_submission_approved") is not True:
        return updated, []
    outbox = execution.get("outbox")
    entries = outbox.get("entries") if isinstance(outbox, dict) else None
    if not isinstance(entries, list):
        raise ExecutionError("invalid_execution_outbox")
    timestamp = int(time.time() if now is None else now)
    rows = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("queue_task_id"):
            continue
        request = build_request(updated, entry)
        row = queue.enqueue(request, owner_token, now=now)
        entry["queue_task_id"] = row["task_id"]
        entry["state"] = row["state"]
        entry["deduplicated"] = bool(row.get("deduplicated"))
        entry["created_at"] = entry.get("created_at") or timestamp
        entry["updated_at"] = timestamp
        rows.append(row)
    return updated, rows
