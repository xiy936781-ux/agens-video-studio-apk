"""Private, expiring, authenticated storage for server-issued AI Director plans.

The browser receives only an opaque plan_id. The full reviewed plan, prompt,
model and owner fingerprint remain in a 0700 directory with 0600 files.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

PLAN_TTL_SECONDS = 3600
RESERVATION_TTL_SECONDS = 300
_PLAN_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_LOCK = threading.RLock()


class PlanStoreError(ValueError):
    pass


def _owner_hash(auth_token: str) -> str:
    token = str(auth_token or "")
    if not token:
        raise PlanStoreError("missing_auth")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cast_hash(characters) -> str:
    rows = []
    for index, row in enumerate(characters if isinstance(characters, list) else []):
        if not isinstance(row, dict):
            continue
        rows.append({key: str(row.get(key) or "").strip()
                     for key in ("id", "name", "appearance", "wardrobe")})
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _prune_expired(root: Path, now: float) -> None:
    """Prune only expired regular plan files; preserve unexpired reservations."""
    for candidate in root.glob("*.json"):
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            record = _read(candidate)
            expired = int(record.get("expires_at") or 0) <= now
            stale_reservation = (record.get("status") == "reserved"
                                 and int(record.get("reserved_until") or 0) <= now)
            if expired and record.get("status") != "reserved":
                candidate.unlink(missing_ok=True)
            elif expired and stale_reservation:
                candidate.unlink(missing_ok=True)
        except Exception:
            # Corrupt and symlinked files are not followed or deleted here.
            continue


def _directory(data_dir: str | os.PathLike[str]) -> Path:
    root = Path(data_dir) / "ai_director_plans"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise PlanStoreError("unsafe_store_directory")
    os.chmod(root, 0o700)
    return root


def _path(data_dir: str | os.PathLike[str], plan_id: str) -> Path:
    if not isinstance(plan_id, str) or not _PLAN_ID_RE.fullmatch(plan_id):
        raise PlanStoreError("invalid_plan_id")
    root = _directory(data_dir)
    path = root / (plan_id + ".json")
    if path.parent != root:
        raise PlanStoreError("invalid_plan_path")
    return path


def _read(path: Path) -> dict[str, Any]:
    try:
        st = path.lstat()
        if not path.is_file() or path.is_symlink() or st.st_size > 12 * 1024 * 1024:
            raise PlanStoreError("unsafe_plan_file")
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PlanStoreError("plan_not_found") from None
    except PlanStoreError:
        raise
    except Exception:
        raise PlanStoreError("invalid_plan_file") from None
    if not isinstance(value, dict):
        raise PlanStoreError("invalid_plan_file")
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    root = path.parent
    payload = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    tmp = root / ("." + path.stem + "." + uuid.uuid4().hex + ".tmp")
    fd = None
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=True) as stream:
            fd = None
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        if fd is not None:
            os.close(fd)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def create_plan(data_dir: str | os.PathLike[str], auth_token: str, plan: dict,
                prompt: str, target_seconds: int, video_model: str, characters=None,
                ttl_seconds: int = PLAN_TTL_SECONDS, now: float | None = None,
                owner_sha256: str | None = None) -> dict:
    if not isinstance(plan, dict):
        raise PlanStoreError("invalid_plan")
    gate = plan.get("ai_quality_gate")
    if not isinstance(gate, dict) or gate.get("status") != "pass" or gate.get("delivery_allowed") is not True:
        raise PlanStoreError("quality_gate_blocked")
    seconds = int(target_seconds)
    if seconds not in (30, 60) or int(plan.get("target_seconds") or 0) != seconds:
        raise PlanStoreError("duration_mismatch")
    if not str(video_model or "").strip():
        raise PlanStoreError("invalid_video_model")
    timestamp = time.time() if now is None else float(now)
    if owner_sha256 is not None and not re.fullmatch(r"^[a-f0-9]{64}$", str(owner_sha256)):
        raise PlanStoreError("invalid_owner_fingerprint")
    plan_id = uuid.uuid4().hex
    record = {
        "schema": 1,
        "plan_id": plan_id,
        "created_at": int(timestamp),
        "expires_at": int(timestamp + max(60, min(int(ttl_seconds), 86400))),
        "owner_sha256": (str(owner_sha256) if owner_sha256 is not None else _owner_hash(auth_token)),
        "cast_sha256": _cast_hash(characters),
        "prompt": str(prompt or "").strip(),
        "prompt_sha256": hashlib.sha256(str(prompt or "").strip().encode("utf-8")).hexdigest(),
        "target_seconds": seconds,
        "video_model": str(video_model),
        "plan_fingerprint": str(plan.get("fingerprint") or ""),
        "status": "ready",
        "reservation_id": None,
        "reserved_until": 0,
        "job_id": None,
        "plan": copy.deepcopy(plan),
    }
    path = _path(data_dir, plan_id)
    with _LOCK:
        _prune_expired(path.parent, timestamp)
        _write(path, record)
    return {"plan_id": plan_id, "expires_at": record["expires_at"],
            "plan_fingerprint": record["plan_fingerprint"]}


def claim_plan(data_dir: str | os.PathLike[str], plan_id: str, auth_token: str,
               target_seconds: int, video_model: str, characters=None,
               now: float | None = None) -> dict:
    timestamp = time.time() if now is None else float(now)
    path = _path(data_dir, plan_id)
    owner = _owner_hash(auth_token)
    with _LOCK:
        record = _read(path)
        if not hmac.compare_digest(str(record.get("owner_sha256") or ""), owner):
            raise PlanStoreError("plan_owner_mismatch")
        if not hmac.compare_digest(str(record.get("cast_sha256") or _cast_hash([])), _cast_hash(characters)):
            raise PlanStoreError("plan_cast_mismatch")
        if int(record.get("expires_at") or 0) <= timestamp:
            raise PlanStoreError("plan_expired")
        if int(record.get("target_seconds") or 0) != int(target_seconds):
            raise PlanStoreError("duration_mismatch")
        if not hmac.compare_digest(str(record.get("video_model") or ""), str(video_model or "")):
            raise PlanStoreError("model_mismatch")
        if record.get("status") == "consumed":
            raise PlanStoreError("plan_already_used")
        if record.get("status") == "reserved" and int(record.get("reserved_until") or 0) > timestamp:
            raise PlanStoreError("plan_in_use")
        plan = record.get("plan")
        gate = plan.get("ai_quality_gate") if isinstance(plan, dict) else None
        if not isinstance(gate, dict) or gate.get("status") != "pass" or gate.get("delivery_allowed") is not True:
            raise PlanStoreError("quality_gate_blocked")
        reservation_id = uuid.uuid4().hex
        record["status"] = "reserved"
        record["reservation_id"] = reservation_id
        record["reserved_until"] = int(timestamp + RESERVATION_TTL_SECONDS)
        _write(path, record)
        return {"reservation_id": reservation_id, "plan": copy.deepcopy(plan),
                "prompt": record.get("prompt", ""), "target_seconds": record["target_seconds"],
                "video_model": record["video_model"], "plan_fingerprint": record.get("plan_fingerprint", "")}


def consume_plan(data_dir: str | os.PathLike[str], plan_id: str, reservation_id: str,
                 job_id: str, now: float | None = None) -> bool:
    timestamp = time.time() if now is None else float(now)
    path = _path(data_dir, plan_id)
    with _LOCK:
        record = _read(path)
        if record.get("status") != "reserved" or not hmac.compare_digest(
                str(record.get("reservation_id") or ""), str(reservation_id or "")):
            return False
        if int(record.get("reserved_until") or 0) <= timestamp:
            return False
        record["status"] = "consumed"
        record["consumed_at"] = int(timestamp)
        record["job_id"] = str(job_id)
        record["reservation_id"] = None
        record["reserved_until"] = 0
        # The job record now owns the immutable storyboard. Keep only a small
        # tombstone to reject replay; do not duplicate the large plan payload.
        record.pop("plan", None)
        record["prompt"] = ""
        _write(path, record)
        return True


def release_plan(data_dir: str | os.PathLike[str], plan_id: str, reservation_id: str) -> bool:
    path = _path(data_dir, plan_id)
    with _LOCK:
        record = _read(path)
        if record.get("status") != "reserved" or not hmac.compare_digest(
                str(record.get("reservation_id") or ""), str(reservation_id or "")):
            return False
        record["status"] = "ready"
        record["reservation_id"] = None
        record["reserved_until"] = 0
        _write(path, record)
        return True
