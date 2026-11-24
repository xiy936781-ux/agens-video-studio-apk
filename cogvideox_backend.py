import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

DEFAULT_BASE_URL = "https://open." + "bigmodel.cn/api/paas/v4"


def get_zhipu_api_key(cfg_dict: dict | None = None) -> str:
    env_key = (os.environ.get("ZHIPU_API_KEY") or "").strip()
    if env_key:
        return env_key
    if isinstance(cfg_dict, dict):
        cfg_key = str(cfg_dict.get("zhipu_api_key") or "").strip()
        if cfg_key:
            return cfg_key
    return ""


def get_zhipu_base_url(cfg_dict: dict | None = None) -> str:
    env_url = (os.environ.get("ZHIPU_BASE_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    if isinstance(cfg_dict, dict):
        cfg_url = str(cfg_dict.get("zhipu_base_url") or "").strip().rstrip("/")
        if cfg_url:
            return cfg_url
    return DEFAULT_BASE_URL


COGVIDEOX_SUPPORTED_SIZES = {"1280x720", "1920x1080", "3840x2160"}


def normalize_cogvideox_size(size_val: str | None) -> str:
    value = str(size_val or "1280x720").strip().lower()
    value = {"720p":"1280x720", "1080p":"1920x1080", "4k":"3840x2160", "2160p":"3840x2160"}.get(value, value)
    if value not in COGVIDEOX_SUPPORTED_SIZES:
        raise ValueError("CogVideoX-Flash 分辨率仅允许 1280x720、1920x1080 或 3840x2160")
    return value


def normalize_cogvideox_fps(fps_val) -> int:
    if isinstance(fps_val, bool) or str(fps_val).strip() not in ("30", "60"):
        raise ValueError("CogVideoX-Flash 帧率仅支持 30 或 60 FPS")
    return int(fps_val)


def normalize_cogvideox_quality(quality_val) -> str:
    value = str(quality_val or "speed").strip().lower()
    if value not in ("speed", "quality"):
        raise ValueError("CogVideoX-Flash quality 仅支持 speed 或 quality")
    return value


def normalize_cogvideox_duration(seconds_val) -> int:
    if isinstance(seconds_val, bool) or str(seconds_val).strip() not in ("5", "10"):
        raise ValueError("CogVideoX-Flash 单段视频时长仅支持 5 或 10 秒")
    return int(seconds_val)


def _http_json(method: str, url: str, api_key: str, payload: dict | None = None, timeout: int = 30) -> tuple[int, dict]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace")
            return status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"raw": raw}
        raise RuntimeError(f"CogVideoX HTTP {exc.code}: {json.dumps(parsed, ensure_ascii=False)}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"CogVideoX network error: {exc.reason}") from exc


def submit_cogvideox_task(
    *,
    prompt: str,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    image_url: str | None = None,
    with_audio: bool = True,
    quality: str = "speed",
    size: str = "1280x720",
    fps: int = 30,
    duration: int = 5,
    timeout: int = 30,
) -> dict:
    if not api_key:
        raise ValueError("Missing Zhipu API key")
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise ValueError("Prompt cannot be empty")

    body: dict = {
        "model": "cogvideox-flash",
        "prompt": clean_prompt,
        "with_audio": bool(with_audio),
        "quality": normalize_cogvideox_quality(quality),
        "size": normalize_cogvideox_size(size),
        "fps": normalize_cogvideox_fps(fps),
        "duration": normalize_cogvideox_duration(duration),
    }
    if image_url and str(image_url).startswith(("http://", "https://")):
        body["image_url"] = str(image_url).strip()

    status, data = _http_json("POST", f"{base_url.rstrip('/')}/videos/generations", api_key, body, timeout=timeout)
    task_id = data.get("id") if isinstance(data, dict) else None
    if not task_id:
        raise RuntimeError(f"CogVideoX submit missing id ({status}): {json.dumps(data, ensure_ascii=False)}")

    return {
        "ok": True,
        "backend": "cogvideox-flash",
        "task_id": str(task_id),
        "video_id": str(task_id),
        "raw": data,
    }


def normalize_cogvideox_status(raw_data: dict) -> dict:
    raw_status = str((raw_data or {}).get("task_status") or "").upper()
    if raw_status == "PROCESSING":
        mapped_status = "processing"
    elif raw_status == "SUCCESS":
        mapped_status = "succeeded"
    elif raw_status == "FAIL":
        mapped_status = "failed"
    else:
        mapped_status = "processing"

    video_url = ""
    cover_url = ""
    results = (raw_data or {}).get("video_result")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        video_url = str(results[0].get("url") or "").strip()
        cover_url = str(results[0].get("cover_image_url") or "").strip()

    err_msg = ""
    if mapped_status == "failed":
        err_msg = str((raw_data or {}).get("message") or (raw_data or {}).get("error") or "CogVideoX task failed")

    out = {
        "status": mapped_status,
        "raw_task_status": raw_status,
        "progress": 100 if mapped_status == "succeeded" else (0 if mapped_status == "failed" else 50),
        "url": video_url,
        "video_url": video_url,
        "cover_image_url": cover_url,
        "error": err_msg,
        "raw": raw_data if isinstance(raw_data, dict) else {},
    }
    if mapped_status == "succeeded" and video_url:
        out["output_url"] = video_url
    return out


def query_cogvideox_task(
    *,
    task_id: str,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: int = 30,
) -> dict:
    if not api_key:
        raise ValueError("Missing Zhipu API key")
    if not task_id:
        raise ValueError("Missing task_id")

    _, data = _http_json(
        "GET",
        f"{base_url.rstrip('/')}/async-result/{quote(str(task_id))}",
        api_key,
        payload=None,
        timeout=timeout,
    )
    return normalize_cogvideox_status(data)


def poll_and_download_cogvideox(
    *,
    task_id: str,
    api_key: str,
    dest_path: Path,
    base_url: str = DEFAULT_BASE_URL,
    interval_sec: float = 5.0,
    timeout_sec: float = 300.0,
) -> dict:
    deadline = time.monotonic() + timeout_sec
    last_info = {}
    while time.monotonic() < deadline:
        info = query_cogvideox_task(task_id=task_id, api_key=api_key, base_url=base_url)
        last_info = info
        if info["status"] == "succeeded":
            video_url = info.get("video_url") or ""
            if not video_url:
                raise RuntimeError("CogVideoX succeeded without video_url")
            dl = download_video_direct(video_url, Path(dest_path))
            if not dl["ok"]:
                raise RuntimeError(dl.get("error") or "CogVideoX download failed")
            return {
                "ok": True,
                "status": "succeeded",
                "file_path": str(dest_path),
                "video_url": video_url,
                "cover_image_url": info.get("cover_image_url") or "",
            }
        if info["status"] == "failed":
            raise RuntimeError(info.get("error") or "CogVideoX task failed")
        time.sleep(max(0.5, float(interval_sec)))
    raise TimeoutError(f"CogVideoX polling timed out after {timeout_sec}s: {last_info}")


def download_video_direct(url: str, dest: Path, max_bytes: int = 500 * 1024 * 1024) -> dict:
    if not str(url).startswith(("http://", "https://")):
        return {"ok": False, "error": "invalid video url scheme"}
    dest_path = Path(dest)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
    try:
        req = urllib.request.Request(str(url), headers={"User-Agent": "AgnesVideoStudio-CogVideoX/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            total = 0
            try:
                with open(tmp_path, "wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            tmp_path.unlink(missing_ok=True)
                            return {"ok": False, "error": "download exceeds max size"}
                        fh.write(chunk)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
        tmp_path.replace(dest_path)
        return {"ok": True, "error": None, "bytes": total, "path": str(dest_path)}
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        return {"ok": False, "error": f"download failed: {exc}"}
