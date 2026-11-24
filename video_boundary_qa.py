"""Low-cost offline visual continuity gate for adjacent rendered video segments."""
import subprocess
import tempfile
from pathlib import Path

WIDTH, HEIGHT = 160, 90
PASS_THRESHOLD = 0.70
FAIL_THRESHOLD = 0.48
FAIL_MAE_THRESHOLD = 0.24
PASS_MAE_THRESHOLD = 0.12


def _frame(path, when, timestamp=None):
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if timestamp is not None:
        command += ["-ss", "%.4f" % max(0.0, float(timestamp))]
    elif when == "last":
        command += ["-sseof", "-0.08"]
    else:
        command += ["-ss", "0"]
    command += ["-i", str(path)]
    command += ["-frames:v", "1", "-vf",
                "scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=gray" %
                (WIDTH, HEIGHT, WIDTH, HEIGHT), "-f", "image2", "-vcodec", "mjpeg", "pipe:1"]
    result = subprocess.run(command, capture_output=True, timeout=30)
    if result.returncode or not result.stdout.startswith(b"\xff\xd8\xff"):
        raise RuntimeError("无法提取片段边界帧")
    return result.stdout


def compare_frame_bytes(left_bytes, right_bytes):
    """Return global and tile SSIM-like similarity plus normalized pixel error."""
    try:
        import numpy as np
        from PIL import Image
        import io
        left = np.asarray(Image.open(io.BytesIO(left_bytes)).convert("L").resize((WIDTH, HEIGHT)), dtype=np.float64)
        right = np.asarray(Image.open(io.BytesIO(right_bytes)).convert("L").resize((WIDTH, HEIGHT)), dtype=np.float64)
    except Exception as exc:
        raise RuntimeError("边界帧解码或数值库不可用：" + str(exc)[:120]) from None
    if left.shape != right.shape or left.size == 0:
        raise RuntimeError("边界帧尺寸不一致")
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    def ssim(a, b):
        ma, mb = float(a.mean()), float(b.mean())
        va, vb = float(a.var()), float(b.var())
        cov = float(((a - ma) * (b - mb)).mean())
        return ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    global_score = ssim(left, right)
    tile_scores = []
    for y in range(0, HEIGHT, 10):
        for x in range(0, WIDTH, 10):
            tile_scores.append(ssim(left[y:y+10, x:x+10], right[y:y+10, x:x+10]))
    tile_score = float(np.mean(tile_scores))
    score = max(-1.0, min(1.0, 0.45 * global_score + 0.55 * tile_score))
    mae = float(np.abs(left - right).mean() / 255.0)
    status = ("pass" if score >= PASS_THRESHOLD and mae <= PASS_MAE_THRESHOLD else
              ("fail" if score < FAIL_THRESHOLD or mae >= FAIL_MAE_THRESHOLD else "review"))
    return {"status": status, "similarity": round(score, 4),
            "global_similarity": round(float(global_score), 4),
            "tile_similarity": round(tile_score, 4),
            "normalized_mae": round(mae, 4)}


def check_boundaries(clips):
    """Inspect every adjacent clip boundary. `clips` may be paths or {path,...} dicts."""
    if len(clips) < 2:
        return {"status": "pass", "checked": 0, "thresholds": {
            "pass": PASS_THRESHOLD, "fail": FAIL_THRESHOLD}, "boundaries": []}
    results = []
    for index in range(len(clips) - 1):
        left_item, right_item = clips[index], clips[index + 1]
        left = left_item["path"] if isinstance(left_item, dict) else left_item
        right = right_item["path"] if isinstance(right_item, dict) else right_item
        left_end = left_item.get("end") if isinstance(left_item, dict) else None
        right_start = right_item.get("start", 0) if isinstance(right_item, dict) else 0
        left_timestamp = (max(0.0, float(left_end) - 0.05) if left_end is not None else None)
        try:
            metrics = compare_frame_bytes(_frame(left, "last", left_timestamp),
                                          _frame(right, "first", right_start))
        except Exception as exc:
            metrics = {"status": "unavailable", "error": str(exc)[:240]}
        metrics["left_segment"] = index
        metrics["right_segment"] = index + 1
        results.append(metrics)
    states = [x["status"] for x in results]
    overall = "fail" if "fail" in states else ("unavailable" if "unavailable" in states else
              ("review" if "review" in states else "pass"))
    return {"status": overall, "checked": len(results),
            "thresholds": {"pass_similarity": PASS_THRESHOLD, "fail_similarity": FAIL_THRESHOLD,
                           "pass_normalized_mae": PASS_MAE_THRESHOLD,
                           "fail_normalized_mae": FAIL_MAE_THRESHOLD},
            "boundaries": results}


def report_fingerprint(report):
    import hashlib, json
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
