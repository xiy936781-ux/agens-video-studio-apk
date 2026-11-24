"""Bounded, privacy-minimized P5 shadow event sink. Fail-open by contract."""
from __future__ import annotations
import fcntl
import json
import os
import re
import time
from pathlib import Path

LOG_NAME = "director-shadow.jsonl"
MAX_ACTIVE_BYTES = 1024 * 1024
BACKUP_COUNT = 3
MAX_RECORD_BYTES = 8192
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_EVENT_ID = re.compile(r"^[0-9a-f]{64}$")
_ISSUE_CODE = re.compile(r"^[a-zA-Z0-9_.:-]{1,96}$")
_STAGE_STATUS = {"pass", "blocked", "not_requested", "not_applicable", "not_applicable_no_tool_use", "skipped"}


def _digest(value):
    return value if isinstance(value, str) and _HEX64.fullmatch(value) else None


def _sanitize(report, production_outcome):
    if not isinstance(report, dict):
        return None
    if report.get("advisory_only") is not True or report.get("may_change_delivery") is not False:
        return None
    if report.get("plan_mutated") is not False or report.get("persistent_writes") != 0:
        return None
    if report.get("provider_calls") != 0 or report.get("vision_calls") != 0 or report.get("video_calls") != 0:
        return None
    if report.get("delivery_gate_unchanged") is not True or report.get("source_plan_unchanged") is not True:
        return None
    event_id = report.get("event_id")
    if not isinstance(event_id, str) or not _EVENT_ID.fullmatch(event_id):
        return None
    stages = report.get("stage_statuses") if isinstance(report.get("stage_statuses"), dict) else {}
    safe_stages = {}
    for key, value in stages.items():
        if isinstance(key, str) and re.fullmatch(r"P[0-9]_[a-zA-Z0-9_]{1,48}", key) and value in _STAGE_STATUS:
            safe_stages[key] = value
    counts = report.get("stage_issue_counts") if isinstance(report.get("stage_issue_counts"), dict) else {}
    safe_counts = {}
    for key, value in counts.items():
        if key in safe_stages and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10000:
            safe_counts[key] = value
    codes = report.get("issue_codes") if isinstance(report.get("issue_codes"), list) else []
    safe_codes = sorted({x for x in codes if isinstance(x, str) and _ISSUE_CODE.fullmatch(x)})[:64]
    status = report.get("status")
    if status not in ("observed", "observer_error"):
        return None
    validator_profile = report.get("validator_profile", "p4_legacy")
    if validator_profile not in ("p4_legacy", "p6", "p6_1", "p6_2"):
        return None
    return {
        "schema": "p5_shadow_event_v1",
        "validator_profile": validator_profile,
        "timestamp": int(time.time()),
        "event_id": event_id,
        "observer_status": status,
        "shadow_status": report.get("shadow_status") if report.get("shadow_status") in ("pass", "blocked") else None,
        "production_outcome": production_outcome if production_outcome in ("completed", "blocked", "unknown") else "unknown",
        "source_plan_sha256": _digest(report.get("source_plan_sha256")),
        "prompt_sha256": _digest(report.get("prompt_sha256")),
        "stage_statuses": safe_stages,
        "stage_issue_counts": safe_counts,
        "issue_codes": safe_codes,
        "delivery_gate_unchanged": report.get("delivery_gate_unchanged") is True,
        "advisory_only": True,
        "may_change_delivery": False,
    }


def append_shadow_report(data_dir, report, *, production_outcome="unknown"):
    """Append one allowlisted event; cap storage at four 1 MiB generations.

    Every error is contained. The caller must never make production flow depend
    on this function's return value.
    """
    lock_fd = None
    try:
        record = _sanitize(report, production_outcome)
        if record is None:
            return False
        line = (json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        if len(line) > MAX_RECORD_BYTES or len(line) >= MAX_ACTIVE_BYTES:
            return False
        root = Path(data_dir)
        if not root.is_dir():
            return False
        target = root / LOG_NAME
        lock_path = root / (LOG_NAME + ".lock")
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        lock_fd = os.open(str(lock_path), flags, 0o600)
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if target.exists() and target.stat().st_size + len(line) > MAX_ACTIVE_BYTES:
            for index in range(BACKUP_COUNT, 1, -1):
                src = root / f"{LOG_NAME}.{index - 1}"
                dst = root / f"{LOG_NAME}.{index}"
                if src.exists():
                    os.replace(src, dst)
            if target.exists():
                os.replace(target, root / f"{LOG_NAME}.1")
        out_flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_NOFOLLOW"):
            out_flags |= os.O_NOFOLLOW
        out_fd = os.open(str(target), out_flags, 0o600)
        try:
            os.fchmod(out_fd, 0o600)
            view = memoryview(line)
            while view:
                written = os.write(out_fd, view)
                if written <= 0:
                    raise OSError("short shadow log write")
                view = view[written:]
        finally:
            os.close(out_fd)
        return True
    except Exception:
        return False
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)
            except Exception:
                pass
