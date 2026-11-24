#!/usr/bin/env python3
"""Fixed local bridge for ordinary Video Studio long-video submission.
No arbitrary host, URL, path, shell, web token, or upstream API key is accepted.
"""
from __future__ import annotations
import json, os, re, stat, sys, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CAP = DATA / ".mcp-video-submit-capability"
ENDPOINT = "http://127.0.0.1:8090/api/jobs"
ALLOWED_MODELS = {"agnes-video-2.5-flash", "agnes-video-2.5"}
MAX_INPUT_BYTES = 20000

def capability() -> str:
    if DATA.is_symlink() or not DATA.is_dir(): raise ValueError("UNSAFE_DATA_DIRECTORY")
    st = CAP.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) != 0o600 or not 48 <= st.st_size <= 256):
        raise ValueError("CAPABILITY_PERMISSIONS")
    value = CAP.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{48,128}", value): raise ValueError("CAPABILITY_FORMAT")
    return value

def main() -> int:
    raw = sys.stdin.read(MAX_INPUT_BYTES + 1)
    if len(raw.encode("utf-8")) > MAX_INPUT_BYTES: raise ValueError("INPUT_TOO_LARGE")
    request = json.loads(raw)
    if not isinstance(request, dict) or set(request) != {"action", "prompt", "target_seconds", "model"}:
        raise ValueError("INVALID_REQUEST_FIELDS")
    prompt, seconds, model = request.get("prompt"), request.get("target_seconds"), request.get("model")
    if request.get("action") != "submit": raise ValueError("INVALID_ACTION")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 12000: raise ValueError("INVALID_PROMPT")
    if isinstance(seconds, bool) or seconds not in (30, 60): raise ValueError("INVALID_DURATION")
    if model not in ALLOWED_MODELS: raise ValueError("INVALID_MODEL")
    body = json.dumps({"prompt": prompt.strip(), "model": model,
                       "target_seconds": seconds, "execution_engine": "legacy"},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Video-Studio-MCP-Capability": capability()})
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            result = json.loads(response.read(256 * 1024).decode("utf-8")); status = response.status
    except urllib.error.HTTPError as exc:
        try: message = str(json.loads(exc.read(8192).decode("utf-8")).get("error") or "VIDEO_STUDIO_HTTP_ERROR")[:160]
        except Exception: message = "VIDEO_STUDIO_HTTP_ERROR"
        print(json.dumps({"ok": False, "http_status": exc.code, "error": message}, ensure_ascii=False)); return 2
    except Exception:
        print(json.dumps({"ok": False, "error": "VIDEO_STUDIO_LOCAL_SUBMISSION_FAILED"}, ensure_ascii=False)); return 2
    if not isinstance(result, dict) or not result.get("id"):
        print(json.dumps({"ok": False, "http_status": status, "error": "INVALID_VIDEO_STUDIO_RESPONSE"}, ensure_ascii=False)); return 2
    fields = ("id", "status", "progress", "model", "total_seconds", "segment_seconds", "num_segments", "merge_status", "created_at")
    summary = {k: result.get(k) for k in fields if k in result}
    print(json.dumps({"ok": True, "http_status": status, **summary,
                      "director_quality_enabled": False, "director_plan_id": None}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "VIDEO_BRIDGE_INTERNAL_ERROR"
        print(json.dumps({"ok": False, "error": message[:160]}, ensure_ascii=False)); raise SystemExit(2)
