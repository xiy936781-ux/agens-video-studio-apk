#!/usr/bin/env python3
"""Narrow local bridge for the existing AI Director task queue.

Only supports submit/get for 30/60s AI Director plans. No video rendering,
network access, arbitrary paths, shell commands, or general file operations.
"""
from __future__ import annotations
import json, os, re, stat, sys
from pathlib import Path
import ai_director_task_store

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CAP = DATA / ".mcp-ai-director-capability"
TASK_ID_RE = re.compile(r"^[a-f0-9]{32}$")
REQUEST_ID_RE = re.compile(r"^[a-f0-9]{32}$")
ALLOWED_MODELS = {"agnes-video-2.5-flash", "agnes-video-2.5"}
MAX_INPUT_BYTES = 1_000_000

def _new_contract_version(data_dir: Path = DATA) -> int:
    """Mirror server.py: new MCP tasks default to v2 shadow unless explicitly disabled."""
    try:
        config = json.loads((Path(data_dir) / "config.json").read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            config = {}
    except Exception:
        config = {}
    return 1 if config.get("ai_director_p7_v2_shadow_enabled", True) is False else 2

def capability() -> str:
    if DATA.is_symlink() or not DATA.is_dir():
        raise ValueError("UNSAFE_DATA_DIRECTORY")
    st = CAP.lstat()
    if not stat.S_ISREG(st.st_mode) or CAP.is_symlink():
        raise ValueError("CAPABILITY_NOT_REGULAR")
    if st.st_uid != os.getuid() or (stat.S_IMODE(st.st_mode) & 0o077):
        raise ValueError("CAPABILITY_PERMISSIONS")
    if st.st_size < 48 or st.st_size > 256:
        raise ValueError("CAPABILITY_SIZE")
    value = CAP.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{48,128}", value):
        raise ValueError("CAPABILITY_FORMAT")
    return value

def summarize_task(task: dict) -> dict:
    out = {k: task.get(k) for k in (
        "task_id", "state", "stage", "progress", "message", "error",
        "created_at", "updated_at", "started_at", "completed_at",
        "attempts", "recoveries", "director_ir_contract_version")}
    if task.get("state") == "completed":
        result = task.get("result") if isinstance(task.get("result"), dict) else {}
        plan = result.get("storyboard") if isinstance(result.get("storyboard"), dict) else {}
        gate = plan.get("ai_quality_gate") if isinstance(plan.get("ai_quality_gate"), dict) else {}
        reviewers = result.get("reviewers") if isinstance(result.get("reviewers"), list) else []
        out["result_summary"] = {
            "plan_id": result.get("plan_id"),
            "plan_expires_at": result.get("plan_expires_at"),
            "title": plan.get("title"),
            "target_seconds": plan.get("target_seconds"),
            "quality_gate_status": gate.get("status"),
            "delivery_allowed": gate.get("delivery_allowed"),
            "reviewer_count": len(reviewers),
        }
    return out

def main() -> int:
    raw = sys.stdin.read(MAX_INPUT_BYTES + 1)
    if len(raw.encode("utf-8")) > MAX_INPUT_BYTES:
        raise ValueError("INPUT_TOO_LARGE")
    request = json.loads(raw)
    if not isinstance(request, dict) or request.get("action") not in ("submit", "get"):
        raise ValueError("INVALID_ACTION")
    if request["action"] == "submit" and os.path.lexists(str(DATA / ".ai-director-frozen")):
        raise ValueError("AI_DIRECTOR_FROZEN")
    token = capability()
    if request["action"] == "submit":
        allowed = {"action", "prompt", "target_seconds", "model", "characters", "client_request_id"}
        if set(request) - allowed:
            raise ValueError("UNEXPECTED_FIELDS")
        prompt = str(request.get("prompt") or "").strip()
        seconds = request.get("target_seconds")
        model = str(request.get("model") or "")
        characters = request.get("characters", [])
        request_id = str(request.get("client_request_id") or "")
        if not prompt or len(prompt) > 12000:
            raise ValueError("INVALID_PROMPT")
        if seconds not in (30, 60):
            raise ValueError("INVALID_DURATION")
        if model not in ALLOWED_MODELS:
            raise ValueError("INVALID_MODEL")
        if not isinstance(characters, list) or len(characters) > 8:
            raise ValueError("INVALID_CHARACTERS")
        if not REQUEST_ID_RE.fullmatch(request_id):
            raise ValueError("INVALID_CLIENT_REQUEST_ID")
        result = ai_director_task_store.create_task(
            DATA, token, prompt, seconds, model,
            characters=characters, client_request_id=request_id,
            director_ir_contract_version=_new_contract_version(DATA))
        print(json.dumps({"ok": True, **result, "video_tasks_created": 0,
                          "video_quota_used_seconds": 0}, ensure_ascii=False))
        return 0
    allowed = {"action", "task_id"}
    if set(request) - allowed:
        raise ValueError("UNEXPECTED_FIELDS")
    task_id = str(request.get("task_id") or "")
    if not TASK_ID_RE.fullmatch(task_id):
        raise ValueError("INVALID_TASK_ID")
    task = ai_director_task_store.get_task(DATA, task_id, token)
    print(json.dumps({"ok": True, **summarize_task(task)}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ai_director_task_store.TaskStoreError as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:160]}, ensure_ascii=False))
        raise SystemExit(2)
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "BRIDGE_INTERNAL_ERROR"
        print(json.dumps({"ok": False, "error": message[:160]}, ensure_ascii=False))
        raise SystemExit(2)
