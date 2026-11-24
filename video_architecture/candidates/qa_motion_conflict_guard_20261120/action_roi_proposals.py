"""Offline, evidence-bound motion-region proposals for manual ROI review.

This is deliberately NOT an object/person/hand detector. It proposes image regions
with temporally repeated local pixel changes. Proposals are untrusted hints and
must be reviewed and described by a human before becoming a shot ROI manifest.
"""
from __future__ import annotations

from collections import deque
import hashlib
import io
import math
from typing import Any


def _components(mask):
    """Return 8-connected components as (x0,y0,x1,y1,area) on a bool array."""
    import numpy as np

    h, w = mask.shape
    seen = np.zeros((h, w), dtype=np.uint8)
    out = []
    ys, xs = np.nonzero(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if seen[sy, sx]:
            continue
        q = deque([(sy, sx)])
        seen[sy, sx] = 1
        minx = maxx = sx
        miny = maxy = sy
        area = 0
        while q:
            y, x = q.popleft()
            area += 1
            minx = min(minx, x); maxx = max(maxx, x)
            miny = min(miny, y); maxy = max(maxy, y)
            for ny in range(max(0, y - 1), min(h, y + 2)):
                for nx in range(max(0, x - 1), min(w, x + 2)):
                    if not seen[ny, nx] and mask[ny, nx]:
                        seen[ny, nx] = 1
                        q.append((ny, nx))
        out.append((minx, miny, maxx + 1, maxy + 1, area))
    return out


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if not inter:
        return 0.0
    aa = (a[2] - a[0]) * (a[3] - a[1])
    bb = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1e-9, aa + bb - inter)


def propose_motion_rois(
    frames: list[dict[str, Any]],
    *,
    action_windows: list[tuple[float, float]] | None = None,
    expected_video_sha256: str | None = None,
    expected_frame_size: tuple[int, int] | list[int] | None = None,
    max_proposals: int = 6,
    analysis_width: int = 192,
    residual_threshold: int = 18,
    min_temporal_hits: int = 2,
    min_component_fraction: float = 0.0012,
    max_component_fraction: float = 0.28,
) -> dict[str, Any]:
    """Propose normalized XYXY boxes from local motion in verified still frames.

    The optional source-video hash and frame dimensions are strict identity gates.
    A global luminance offset is removed for each pair, and broadly changing pairs
    (cuts/whole-frame movement) are excluded instead of producing giant boxes.
    """
    result: dict[str, Any] = {
        "schema": "action_roi_proposals.v1",
        "method": "local-temporal-residual-components-v1",
        "available": False,
        "semantic_detection": False,
        "human_confirmation_required": True,
        "proposals": [],
        "diagnostics": {"input_frame_count": len(frames) if isinstance(frames, list) else 0},
        "interpretation": "candidate_motion_regions_only_not_objects_or_actions",
    }
    try:
        import numpy as np
        from PIL import Image, ImageFilter

        if not isinstance(frames, list) or len(frames) < 3:
            result["error"] = "at_least_three_frames_required"
            return result
        parsed = []
        original_size = None
        seen_times = set()
        for row in frames:
            if not isinstance(row, dict) or not isinstance(row.get("bytes"), (bytes, bytearray)):
                continue
            ts = float(row.get("time_seconds"))
            if not math.isfinite(ts) or ts < 0 or ts in seen_times:
                result["error"] = "invalid_or_duplicate_frame_timestamp"
                return result
            seen_times.add(ts)
            raw = bytes(row["bytes"])
            image = Image.open(io.BytesIO(raw)).convert("L")
            if original_size is None:
                original_size = image.size
            if image.size != original_size:
                result["error"] = "inconsistent_frame_dimensions"
                return result
            digest = hashlib.sha256(raw).hexdigest()
            supplied = str(row.get("sha256") or "").lower()
            if supplied and supplied != digest:
                result["error"] = "frame_sha256_mismatch"
                return result
            new_h = max(1, int(round(image.height * analysis_width / image.width)))
            small = image.resize((analysis_width, new_h), Image.Resampling.BILINEAR)
            parsed.append((ts, np.asarray(small, dtype=np.int16), digest))
        if len(parsed) < 3:
            result["error"] = "insufficient_valid_frames"
            return result
        parsed.sort(key=lambda x: x[0])
        if any(parsed[i][0] >= parsed[i + 1][0] for i in range(len(parsed) - 1)):
            result["error"] = "non_increasing_frame_timestamps"
            return result
        if expected_frame_size is not None and list(original_size) != list(expected_frame_size):
            result["diagnostics"]["frame_size_match"] = False
            result["error"] = "expected_frame_size_mismatch"
            return result
        result["diagnostics"]["frame_size_match"] = True if expected_frame_size is not None else None
        if expected_video_sha256:
            if not isinstance(expected_video_sha256, str) or len(expected_video_sha256) != 64:
                result["error"] = "invalid_expected_video_sha256"
                return result
            result["diagnostics"]["video_identity_bound"] = True
        else:
            result["diagnostics"]["video_identity_bound"] = False

        windows = [(float(a), float(b)) for a, b in (action_windows or [])]
        if any(not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b) for a, b in windows):
            result["error"] = "invalid_action_windows"
            return result
        h, w = parsed[0][1].shape
        # Coarse, interpretable 4x3 tiles avoid overfitting JPEG texture.
        grid_x, grid_y = 4, 3
        tile_hits = np.zeros((grid_y, grid_x), dtype=np.uint16)
        tile_energy = np.zeros((grid_y, grid_x), dtype=np.float32)
        tile_changed = np.zeros((grid_y, grid_x), dtype=np.float32)
        tile_times = {}
        eligible = 0
        excluded_global = 0
        pair_rows = []
        for (t0, first, _), (t1, second, _) in zip(parsed, parsed[1:]):
            midpoint = (t0 + t1) / 2.0
            if windows and not any(a <= midpoint <= b for a, b in windows):
                continue
            signed = second - first
            offset = float(np.median(signed))
            residual = np.abs(signed - offset)
            active_tiles = []
            tile_metrics = {}
            for gy in range(grid_y):
                for gx in range(grid_x):
                    x0, x1 = gx * w // grid_x, (gx + 1) * w // grid_x
                    y0, y1 = gy * h // grid_y, (gy + 1) * h // grid_y
                    crop = residual[y0:y1, x0:x1]
                    changed_ratio = float((crop >= residual_threshold).mean())
                    mean_delta = float(crop.mean())
                    tile_metrics[(gx, gy)] = (changed_ratio, mean_delta)
                    if changed_ratio >= 0.08 and mean_delta >= 6.0:
                        active_tiles.append((gx, gy))
            if len(active_tiles) > 8:
                excluded_global += 1
                continue
            strong_single_tile = (len(active_tiles) == 1 and
                                  tile_metrics[active_tiles[0]][0] >= 0.15 and
                                  tile_metrics[active_tiles[0]][1] >= 10.0)
            if not (2 <= len(active_tiles) <= 8) and not strong_single_tile:
                continue
            eligible += 1
            for gx, gy in active_tiles:
                ratio, mean_delta = tile_metrics[(gx, gy)]
                tile_hits[gy, gx] += 1
                tile_energy[gy, gx] += mean_delta
                tile_changed[gy, gx] += ratio
                tile_times.setdefault((gx, gy), []).append((t0, t1))
            pair_rows.append({"start_seconds": round(t0, 3), "end_seconds": round(t1, 3),
                              "active_tile_count": len(active_tiles),
                              "active_tiles": [[x, y] for x, y in active_tiles],
                              "median_luminance_offset": round(offset, 2)})
        result["diagnostics"].update({
            "original_frame_size": list(original_size),
            "analysis_size": [w, h],
            "tile_grid": [grid_x, grid_y],
            "eligible_local_pair_count": eligible,
            "excluded_global_change_pair_count": excluded_global,
            "action_windows_applied": [[round(a, 3), round(b, 3)] for a, b in windows],
            "pair_metrics": pair_rows,
            "tile_active_pair_counts": tile_hits.tolist(),
        })
        if eligible < 2:
            result["available"] = True
            result["error"] = "insufficient_local_motion_pairs"
            return result
        required_hits = max(int(min_temporal_hits), int(math.ceil(eligible * 0.16)))
        candidates = []
        for gy in range(grid_y):
            for gx in range(grid_x):
                count = int(tile_hits[gy, gx])
                if count < required_hits:
                    continue
                mean_delta = float(tile_energy[gy, gx] / count)
                mean_changed = float(tile_changed[gy, gx] / count)
                support = count / float(eligible)
                score = min(1.0, 0.55 * support + 0.25 * min(1.0, mean_delta / 30.0)
                            + 0.20 * min(1.0, mean_changed / 0.35))
                pad_x, pad_y = 0.02, 0.02
                box = [max(0.0, gx / grid_x - pad_x),
                       max(0.0, gy / grid_y - pad_y),
                       min(1.0, (gx + 1) / grid_x + pad_x),
                       min(1.0, (gy + 1) / grid_y + pad_y)]
                spans = tile_times.get((gx, gy), [])
                candidates.append({
                    "_box": box,
                    "motion_score": round(score, 3),
                    "temporal_support_fraction": round(support, 4),
                    "mean_changed_ratio": round(mean_changed, 4),
                    "mean_residual_energy": round(mean_delta, 3),
                    "active_pair_count": count,
                    "time_window": {"start_seconds": round(min(x[0] for x in spans), 3),
                                    "end_seconds": round(max(x[1] for x in spans), 3)},
                    "tile": [gx, gy],
                })
        candidates.sort(key=lambda x: (x["motion_score"], x["active_pair_count"],
                                       x["mean_residual_energy"]), reverse=True)
        proposals = []
        for row in candidates[:max(1, min(int(max_proposals), 12))]:
            box = [round(float(x), 4) for x in row.pop("_box")]
            proposals.append({
                "id": f"motion_candidate_{len(proposals)+1:02d}",
                "role_suggestion": "unclassified_motion_region",
                "target": "请人工确认框内是什么",
                "bbox": box,
                "time_window": row.pop("time_window"),
                "expected_motion": "请人工描述应发生的动作",
                "provenance": "local_pixel_motion_proposal",
                **row,
            })
        result.update({"available": True, "proposals": proposals,
                       "diagnostics": {**result["diagnostics"],
                           "required_temporal_hits": required_hits,
                           "returned_proposal_count": len(proposals)}})
        if not proposals:
            result["diagnostics"]["note"] = "no_tile_met_conservative_motion_thresholds"
        return result
    except Exception as exc:
        result["error"] = "motion_proposal_analysis_failed"
        result["diagnostics"]["exception_type"] = type(exc).__name__
        return result
