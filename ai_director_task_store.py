"""Durable, owner-bound queue and checkpoints for asynchronous AI Director runs."""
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

TASK_TTL_SECONDS = 48 * 3600
MAX_ACTIVE_TASKS = 4
MAX_TASK_FILE_BYTES = 32 * 1024 * 1024
_TASK_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_LOCK = threading.RLock()
_ALLOWED_MODELS = {"agnes-video-2.5-flash", "agnes-video-2.5"}
_PROGRESS = {
    "queued": 0, "story_architect": 7, "screenwriter": 15,
    "storyboard": 24, "action_director": 34,
    "continuity_supervisor": 43, "cinematographer": 51,
    "prompt_engineer": 59, "pre_review_validation": 64,
    "review_started": 66, "review_cycle_completed": 86,
    "repair_shot_applied": 91, "repair_applied": 94,
    "completed": 100,
}


class TaskStoreError(ValueError):
    pass


def _owner_hash(auth_token: str) -> str:
    token = str(auth_token or "")
    if not token:
        raise TaskStoreError("missing_auth")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _directory(data_dir: str | os.PathLike[str]) -> Path:
    root = Path(data_dir) / "ai_director_tasks"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise TaskStoreError("unsafe_task_directory")
    os.chmod(root, 0o700)
    return root


def _path(data_dir: str | os.PathLike[str], task_id: str) -> Path:
    if not isinstance(task_id, str) or not _TASK_ID_RE.fullmatch(task_id):
        raise TaskStoreError("invalid_task_id")
    root = _directory(data_dir)
    path = root / (task_id + ".json")
    if path.parent != root:
        raise TaskStoreError("invalid_task_path")
    return path


def _read(path: Path) -> dict[str, Any]:
    try:
        st = path.lstat()
        if path.is_symlink() or not path.is_file() or st.st_size > MAX_TASK_FILE_BYTES:
            raise TaskStoreError("unsafe_task_file")
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise TaskStoreError("task_not_found") from None
    except TaskStoreError:
        raise
    except Exception:
        raise TaskStoreError("invalid_task_file") from None
    if not isinstance(value, dict):
        raise TaskStoreError("invalid_task_file")
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    root = path.parent
    payload = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if len(payload) > MAX_TASK_FILE_BYTES:
        raise TaskStoreError("task_checkpoint_too_large")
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


def _public_progress(stage: str, state: dict | None = None) -> int:
    if stage.startswith("reviewer_completed:"):
        reviews = ((state or {}).get("active_review") or {}).get("reviews") or {}
        return min(85, 66 + 4 * len(reviews))
    if stage.startswith("repair_"):
        return 92
    return _PROGRESS.get(stage, 3)


def _prune(root: Path, now: float) -> None:
    for path in root.glob("*.json"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            record = _read(path)
            if int(record.get("updated_at") or record.get("created_at") or 0) + TASK_TTL_SECONDS <= now:
                if record.get("state") not in ("queued", "running"):
                    path.unlink(missing_ok=True)
        except Exception:
            continue


def create_task(data_dir: str | os.PathLike[str], auth_token: str, prompt: str,
                target_seconds: int, model: str, characters=None,
                now: float | None = None, client_request_id: str | None = None,
                director_ir_contract_version: int = 1) -> dict:
    prompt = str(prompt or "").strip()
    seconds = int(target_seconds)
    model = str(model or "").strip()
    if not prompt or len(prompt) > 12000:
        raise TaskStoreError("invalid_prompt")
    if seconds not in (30, 60):
        raise TaskStoreError("invalid_duration")
    if model not in _ALLOWED_MODELS:
        raise TaskStoreError("invalid_model")
    if (isinstance(director_ir_contract_version, bool) or
            not isinstance(director_ir_contract_version, int) or
            director_ir_contract_version not in (1, 2)):
        raise TaskStoreError("invalid_director_ir_contract_version")
    cast = []
    for index, row in enumerate(characters if isinstance(characters, list) else []):
        if not isinstance(row, dict):
            continue
        cast.append({key: str(row.get(key) or "").strip()[:4000]
                     for key in ("id", "name", "appearance", "wardrobe")})
        if len(cast) >= 8:
            break
    if len(cast) != len(characters or []):
        # Silently dropping malformed rows would make the resulting plan differ
        # from what the client believes it submitted.
        raise TaskStoreError("invalid_characters")
    timestamp = int(time.time() if now is None else now)
    owner = _owner_hash(auth_token)
    request_id = str(client_request_id or "").strip()
    if request_id and not _TASK_ID_RE.fullmatch(request_id):
        raise TaskStoreError("invalid_client_request_id")
    task_input = {"prompt": prompt, "target_seconds": seconds, "model": model, "characters": cast}
    # Preserve legacy v1 idempotency hashes; v2 is a distinct request identity.
    hash_input = task_input if director_ir_contract_version == 1 else {
        **task_input, "director_ir_contract_version": director_ir_contract_version}
    input_sha256 = hashlib.sha256(json.dumps(
        hash_input, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    task_id = uuid.uuid4().hex
    record = {
        "schema": 1, "task_id": task_id,
        "director_ir_contract_version": director_ir_contract_version,
        "created_at": timestamp, "updated_at": timestamp,
        "owner_sha256": owner,
        "client_request_id": request_id or None,
        "input_sha256": input_sha256,
        "state": "queued", "stage": "queued", "progress": 0,
        "message": "已进入 AI 导演策划队列", "error": None,
        "started_at": None, "completed_at": None,
        "attempts": 0, "recoveries": 0,
        "input": task_input,
        "resume_state": {}, "result": None,
    }
    root = _directory(data_dir)
    with _LOCK:
        _prune(root, timestamp)
        active = 0
        for item in root.glob("*.json"):
            try:
                if item.is_symlink() or not item.is_file():
                    continue
                previous = _read(item)
                if (request_id and previous.get("client_request_id") == request_id
                        and hmac.compare_digest(str(previous.get("owner_sha256") or ""), owner)):
                    if not hmac.compare_digest(str(previous.get("input_sha256") or ""), input_sha256):
                        raise TaskStoreError("client_request_conflict")
                    return {"task_id": previous["task_id"], "state": previous["state"],
                            "created_at": previous.get("created_at", timestamp), "existing": True,
                            "director_ir_contract_version": int(previous.get("director_ir_contract_version") or 1)}
                if previous.get("state") in ("queued", "running"):
                    active += 1
            except TaskStoreError as exc:
                if str(exc) == "client_request_conflict":
                    raise
                continue
            except Exception:
                continue
        if active >= MAX_ACTIVE_TASKS:
            raise TaskStoreError("queue_full")
        _write(root / (task_id + ".json"), record)
    return {"task_id": task_id, "state": "queued", "created_at": timestamp,
            "director_ir_contract_version": director_ir_contract_version}


def claim_next_task(data_dir: str | os.PathLike[str], now: float | None = None) -> dict | None:
    timestamp = int(time.time() if now is None else now)
    root = _directory(data_dir)
    with _LOCK:
        paths = []
        for path in root.glob("*.json"):
            try:
                record = _read(path)
                if record.get("state") == "queued":
                    paths.append((int(record.get("created_at") or 0), path.name, path))
            except Exception:
                continue
        for _, _, path in sorted(paths):
            record = _read(path)
            if record.get("state") != "queued":
                continue
            record["state"] = "running"
            record["started_at"] = record.get("started_at") or timestamp
            record["updated_at"] = timestamp
            record["attempts"] = int(record.get("attempts") or 0) + 1
            record["message"] = "正在从最近的安全检查点执行策划"
            _write(path, record)
            return copy.deepcopy(record)
    return None


def checkpoint_task(data_dir: str | os.PathLike[str], task_id: str,
                    stage: str, resume_state: dict, now: float | None = None) -> bool:
    timestamp = int(time.time() if now is None else now)
    path = _path(data_dir, task_id)
    if not isinstance(resume_state, dict):
        raise TaskStoreError("invalid_checkpoint")
    with _LOCK:
        record = _read(path)
        if record.get("state") != "running":
            return False
        stage = str(stage or "working")[:80]
        record["resume_state"] = copy.deepcopy(resume_state)
        record["stage"] = stage
        record["progress"] = _public_progress(stage, resume_state)
        record["message"] = "已保存检查点：" + stage
        record["updated_at"] = timestamp
        _write(path, record)
        return True


def complete_task(data_dir: str | os.PathLike[str], task_id: str,
                  plan_id: str, plan_expires_at: int, plan: dict,
                  now: float | None = None) -> bool:
    timestamp = int(time.time() if now is None else now)
    path = _path(data_dir, task_id)
    if not isinstance(plan, dict):
        raise TaskStoreError("invalid_result")
    gate = plan.get("ai_quality_gate")
    if not isinstance(gate, dict) or gate.get("status") != "pass" or gate.get("delivery_allowed") is not True:
        raise TaskStoreError("quality_gate_blocked")
    if not re.fullmatch(r"^[a-f0-9]{32}$", str(plan_id or "")):
        raise TaskStoreError("invalid_plan_id")
    team = plan.get("ai_director_team") or {}
    history = team.get("history") or []
    last = history[-1] if history and isinstance(history[-1], dict) else {}
    output = {
        "plan_id": plan_id, "plan_expires_at": int(plan_expires_at),
        "storyboard": copy.deepcopy(plan),
        "review_cycle": team.get("review_cycles"),
        "reviewers": copy.deepcopy(last.get("reviews") or []),
    }
    with _LOCK:
        record = _read(path)
        if record.get("state") != "running":
            return False
        record["state"] = "completed"
        record["stage"] = "completed"
        record["progress"] = 100
        record["message"] = "五位独立审核员全部通过；方案已保存，可提交视频任务"
        record["result"] = output
        record["resume_state"] = {}
        record["completed_at"] = timestamp
        record["updated_at"] = timestamp
        _write(path, record)
        return True


def fail_task(data_dir: str | os.PathLike[str], task_id: str,
              error: str, now: float | None = None) -> bool:
    timestamp = int(time.time() if now is None else now)
    path = _path(data_dir, task_id)
    with _LOCK:
        record = _read(path)
        if record.get("state") != "running":
            return False
        record["state"] = "failed"
        record["stage"] = "failed"
        record["message"] = "策划未完成；没有创建视频任务"
        record["error"] = str(error or "AI 导演策划失败")[:600]
        record["completed_at"] = timestamp
        record["updated_at"] = timestamp
        _write(path, record)
        return True


def recover_running_tasks(data_dir: str | os.PathLike[str], now: float | None = None) -> int:
    """Requeue tasks left running by a process exit; run_ai_director resumes checkpoints."""
    timestamp = int(time.time() if now is None else now)
    root = _directory(data_dir)
    recovered = 0
    with _LOCK:
        for path in root.glob("*.json"):
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                record = _read(path)
                if record.get("state") != "running":
                    continue
                record["state"] = "queued"
                record["recoveries"] = int(record.get("recoveries") or 0) + 1
                record["updated_at"] = timestamp
                record["message"] = "检测到服务中断；将从最近检查点续跑"
                _write(path, record)
                recovered += 1
            except Exception:
                continue
    return recovered


def get_task(data_dir: str | os.PathLike[str], task_id: str,
             auth_token: str) -> dict:
    path = _path(data_dir, task_id)
    owner = _owner_hash(auth_token)
    with _LOCK:
        record = _read(path)
        if not hmac.compare_digest(str(record.get("owner_sha256") or ""), owner):
            raise TaskStoreError("task_not_found")
        result = {
            "task_id": record.get("task_id"),
            "director_ir_contract_version": int(record.get("director_ir_contract_version") or 1),
            "state": record.get("state"), "stage": record.get("stage"),
            "progress": int(record.get("progress") or 0),
            "message": record.get("message"), "error": record.get("error"),
            "created_at": record.get("created_at"), "updated_at": record.get("updated_at"),
            "started_at": record.get("started_at"), "completed_at": record.get("completed_at"),
            "attempts": int(record.get("attempts") or 0),
            "recoveries": int(record.get("recoveries") or 0),
            "input": copy.deepcopy(record.get("input") or {}),
        }
        if record.get("state") == "completed":
            result["result"] = copy.deepcopy(record.get("result") or {})
        return result

def get_task_by_request(data_dir: str | os.PathLike[str], client_request_id: str,
                        auth_token: str) -> dict:
    request_id = str(client_request_id or "")
    if not _TASK_ID_RE.fullmatch(request_id):
        raise TaskStoreError("invalid_client_request_id")
    owner = _owner_hash(auth_token)
    root = _directory(data_dir)
    with _LOCK:
        matches = []
        for path in root.glob("*.json"):
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                record = _read(path)
                if (record.get("client_request_id") == request_id
                        and hmac.compare_digest(str(record.get("owner_sha256") or ""), owner)):
                    matches.append(record)
            except Exception:
                continue
        if not matches:
            raise TaskStoreError("task_not_found")
        record = max(matches, key=lambda row: int(row.get("created_at") or 0))
        task_id = record.get("task_id")
    return get_task(data_dir, str(task_id), auth_token)

