"""Secure end-frame extraction and keyframe chaining for long-video shots."""
import base64
import hashlib
import math
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

MAX_VIDEO_SECONDS = 90.0
MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_FRAME_SIDE = 1280


class ContinuityFrameError(RuntimeError):
    pass


def _duration(video_path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
        capture_output=True, text=True, timeout=20)
    if result.returncode != 0:
        raise ContinuityFrameError("无法读取上一段视频时长")
    try:
        seconds = float(result.stdout.strip())
    except (TypeError, ValueError):
        raise ContinuityFrameError("上一段视频时长无效") from None
    if not math.isfinite(seconds) or seconds <= 0 or seconds > MAX_VIDEO_SECONDS:
        raise ContinuityFrameError("上一段视频时长超出连续性处理范围")
    return seconds


def extract_last_frame_bytes(video_path):
    """Extract the last decodable frame as a bounded JPEG byte string."""
    path = Path(video_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
        raise ContinuityFrameError("上一段视频文件不存在或无效")
    duration = _duration(path)
    seek = max(0.0, duration - 0.12)
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", "%.3f" % seek,
         "-i", str(path), "-frames:v", "1", "-vf",
         "scale=%d:%d:force_original_aspect_ratio=decrease" % (MAX_FRAME_SIDE, MAX_FRAME_SIDE),
         "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
        capture_output=True, timeout=30)
    raw = result.stdout or b""
    if result.returncode != 0 or not raw.startswith(b"\xff\xd8\xff"):
        raise ContinuityFrameError("无法从上一段视频提取末帧")
    if len(raw) > MAX_FRAME_BYTES:
        raise ContinuityFrameError("连续性参考帧超过 2MB 限制")
    return raw


def save_frame(data_dir, parent_id, source_segment_index, raw):
    """Persist one generated frame beneath a private, job-scoped directory."""
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        raise ContinuityFrameError("长视频任务 ID 无效")
    if not isinstance(raw, bytes) or not raw.startswith(b"\xff\xd8\xff") or not raw or len(raw) > MAX_FRAME_BYTES:
        raise ContinuityFrameError("连续性参考帧数据无效")
    base = Path(data_dir).resolve() / "continuity_frames"
    root = base / parent_id
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(base, 0o700)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    name = "seg_%02d_end.jpg" % int(source_segment_index)
    dest = root / name
    tmp = root / (name + ".tmp")
    try:
        with tmp.open("wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        tmp.replace(dest)
        os.chmod(dest, 0o600)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {"relative_path": str(dest.relative_to(Path(data_dir).resolve())),
            "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
            "source_segment_index": int(source_segment_index)}


def load_frame_data_uri(data_dir, metadata):
    """Load a previously persisted frame after strict path, signature and hash checks."""
    if not isinstance(metadata, dict):
        raise ContinuityFrameError("连续性参考帧元数据缺失")
    root = Path(data_dir).resolve()
    path = (root / str(metadata.get("relative_path") or "")).resolve()
    if not path.is_relative_to(root) or path.is_symlink() or not path.is_file():
        raise ContinuityFrameError("连续性参考帧文件路径无效")
    raw = path.read_bytes()
    if not raw.startswith(b"\xff\xd8\xff") or not raw or len(raw) > MAX_FRAME_BYTES:
        raise ContinuityFrameError("连续性参考帧文件无效")
    expected = str(metadata.get("sha256") or "")
    actual = hashlib.sha256(raw).hexdigest()
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or actual != expected:
        raise ContinuityFrameError("连续性参考帧校验失败")
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")



PUBLIC_FRAME_REMOTE = "gdrive:AgnesVideoStudio/continuity"
PUBLIC_FRAME_LINK_TTL = "6h"
PUBLIC_FRAME_TTL_SECONDS = 6 * 60 * 60

def _public_frame_remote_root():
    """Resolve a constrained rclone remote root; never accept local paths."""
    import os
    value = os.environ.get("AGNES_VIDEO_FRAME_REMOTE", PUBLIC_FRAME_REMOTE).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+:[A-Za-z0-9_./-]+", value):
        raise ContinuityFrameError("公开首帧存储配置无效")
    parts = value.split(":", 1)[1].split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ContinuityFrameError("公开首帧存储路径无效")
    return value.rstrip("/")

def _cleanup_remote_frame_path(remote_path):
    root = _public_frame_remote_root()
    if (not isinstance(remote_path, str) or not remote_path.startswith(root + "/")
            or not re.fullmatch(r"gdrive:AgnesVideoStudio/continuity/lv_[0-9]{10,20}/seg_0[0-5]_[a-f0-9]{16}\.jpg", remote_path)):
        return False
    try:
        unlink = subprocess.run(
            ["rclone", "link", "--unlink", remote_path],
            capture_output=True, text=True, timeout=30)
        if unlink.returncode != 0:
            return False
        delete = subprocess.run(
            ["rclone", "deletefile", remote_path],
            capture_output=True, text=True, timeout=45)
        return delete.returncode == 0
    except Exception:
        return False


def publish_end_frame_url(data_dir, parent_id, source_segment_index, metadata):
    """Upload a verified JPEG to Drive and return an anonymous HTTPS image URL.

    Agnes Video 2.5 keyframe mode requires a publicly fetchable image URL; a
    local data: URI is not a valid first_frame value. The generated share is
    time-bounded and must be revoked once the downstream video job is terminal.
    """
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        raise ContinuityFrameError("公开首帧任务 ID 无效")
    try:
        index = int(source_segment_index)
    except (TypeError, ValueError):
        raise ContinuityFrameError("公开首帧片段编号无效") from None
    if not 0 <= index < 6:
        raise ContinuityFrameError("公开首帧片段编号超出范围")
    # Reuse the strict path/hash/signature validation used by private QA.
    data_uri = load_frame_data_uri(data_dir, metadata)
    encoded = data_uri.split(",", 1)[1]
    raw = base64.b64decode(encoded, validate=True)
    if not raw.startswith(b"\xff\xd8\xff") or len(raw) > MAX_FRAME_BYTES:
        raise ContinuityFrameError("公开首帧 JPEG 无效或超出大小限制")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != str(metadata.get("sha256") or ""):
        raise ContinuityFrameError("公开首帧哈希校验失败")

    root = Path(data_dir).resolve()
    local_path = (root / str(metadata.get("relative_path") or "")).resolve()
    if not local_path.is_relative_to(root) or local_path.is_symlink() or not local_path.is_file():
        raise ContinuityFrameError("公开首帧本地文件路径无效")
    remote_root = _public_frame_remote_root()
    remote_path = ("%s/%s/seg_%02d_%s.jpg" %
                   (remote_root, parent_id, index, digest[:16]))

    try:
        uploaded = subprocess.run(
            ["rclone", "copyto", str(local_path), remote_path,
             "--retries", "1", "--low-level-retries", "1"],
            capture_output=True, text=True, timeout=90)
    except Exception:
        raise ContinuityFrameError("首帧上传器无法启动或超时") from None
    if uploaded.returncode != 0:
        raise ContinuityFrameError("首帧上传到临时媒体存储失败")

    try:
        shared = subprocess.run(
            ["rclone", "link", "--expire", PUBLIC_FRAME_LINK_TTL, remote_path],
            capture_output=True, text=True, timeout=45)
    except Exception:
        raise ContinuityFrameError("首帧临时公开链接创建失败") from None
    if shared.returncode != 0:
        raise ContinuityFrameError("首帧临时公开链接创建失败")
    candidates = re.findall(r"https://[^\s]+", shared.stdout or "")
    if not candidates:
        _cleanup_remote_frame_path(remote_path)
        raise ContinuityFrameError("首帧公开链接响应格式无效")
    share_url = candidates[-1].rstrip(".,)")
    parsed = urlparse(share_url)
    file_id = (parse_qs(parsed.query).get("id") or [None])[0]
    if not file_id:
        match = re.fullmatch(r"/file/d/([A-Za-z0-9_-]+)/?(?:.*)", parsed.path)
        if match:
            file_id = match.group(1)
    if not file_id or parsed.scheme != "https" or parsed.hostname not in (
            "drive.google.com", "www.drive.google.com"):
        _cleanup_remote_frame_path(remote_path)
        raise ContinuityFrameError("首帧公开链接不是受支持的 Google Drive 文件链接")

    # Use the Drive download host directly so the model receives image/jpeg,
    # not Drive's HTML preview page. Verify anonymous access and exact bytes.
    direct_url = "https://drive.usercontent.google.com/download?id=%s&export=download" % quote(file_id, safe="")
    request = urllib.request.Request(direct_url, headers={"User-Agent": "AgnesVideoStudio/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            content_type = str(response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
            returned = response.read(MAX_FRAME_BYTES + 1)
            final = urlparse(response.geturl())
    except Exception:
        _cleanup_remote_frame_path(remote_path)
        raise ContinuityFrameError("无法匿名读取已上传的首帧图片") from None
    if (final.scheme != "https" or final.hostname != "drive.usercontent.google.com"
            or content_type != "image/jpeg" or returned != raw):
        _cleanup_remote_frame_path(remote_path)
        raise ContinuityFrameError("首帧公开直链验证失败（类型、地址或内容不匹配）")

    asset = {
        "provider": "rclone-google-drive", "remote_path": remote_path,
        "file_id": file_id, "sha256": digest, "bytes": len(raw),
        "source_segment_index": index, "created_at": int(time.time()),
        "expires_at": int(time.time()) + PUBLIC_FRAME_TTL_SECONDS,
        "url_host": final.hostname,
    }
    return direct_url, asset

def revoke_public_end_frame(asset):
    """Revoke public permission and remove only an app-owned temporary frame."""
    if not isinstance(asset, dict) or asset.get("provider") != "rclone-google-drive":
        return False
    return _cleanup_remote_frame_path(str(asset.get("remote_path") or ""))


def prepare_end_frame(data_dir, out_dir, parent_id, source_segment_index,
                      source_segment, download_fn):
    """Reuse a verified end frame or download the predecessor and extract it."""
    cached = source_segment.get("end_frame_reference") if isinstance(source_segment, dict) else None
    if cached:
        try:
            load_frame_data_uri(data_dir, cached)
            return cached
        except ContinuityFrameError:
            pass
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        raise ContinuityFrameError("长视频任务 ID 无效")
    try:
        source_segment_index = int(source_segment_index)
    except (TypeError, ValueError):
        raise ContinuityFrameError("前序片段编号无效") from None
    if not 0 <= source_segment_index < 6:
        raise ContinuityFrameError("前序片段编号超出范围")
    url = (source_segment or {}).get("url") or (source_segment or {}).get("video_url")
    if not isinstance(url, str) or not url:
        raise ContinuityFrameError("上一段已完成，但没有可用视频地址")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ContinuityFrameError("上一段视频地址格式无效")
    out_root = Path(out_dir).resolve()
    work_root = out_root / "continuity_work"
    if work_root.is_symlink():
        raise ContinuityFrameError("连续性临时目录路径无效")
    work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(work_root, 0o700)
    if not work_root.resolve().is_relative_to(out_root):
        raise ContinuityFrameError("连续性临时目录越界")
    work_dir = work_root / (str(parent_id) + "_seg_%02d" % source_segment_index)
    if work_dir.is_symlink():
        raise ContinuityFrameError("连续性片段目录路径无效")
    work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(work_dir, 0o700)
    if not work_dir.resolve().is_relative_to(work_root.resolve()):
        raise ContinuityFrameError("连续性片段目录越界")
    video_path = work_dir / "source.mp4"
    part_path = video_path.with_suffix(".part")
    if video_path.is_symlink() or part_path.is_symlink():
        video_path.unlink(missing_ok=True)
        part_path.unlink(missing_ok=True)
    else:
        video_path.unlink(missing_ok=True)
        part_path.unlink(missing_ok=True)
    try:
        result = download_fn(url, video_path)
        if not isinstance(result, dict) or not result.get("ok"):
            raise ContinuityFrameError("上一段下载失败或超过安全下载限制")
        raw = extract_last_frame_bytes(video_path)
        return save_frame(data_dir, parent_id, source_segment_index, raw)
    finally:
        video_path.unlink(missing_ok=True)
        try:
            work_dir.rmdir()
        except OSError:
            pass
