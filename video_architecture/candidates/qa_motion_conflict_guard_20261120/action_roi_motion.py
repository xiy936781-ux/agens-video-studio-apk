"""Storyboard-authored ROI motion evidence prototype.

This module does not detect people, hands, or objects. A region must be explicitly
provided by an author/reviewer. Pixel motion inside that region is evidence only.
"""
from __future__ import annotations


def validate_action_rois(roi_spec):
    if not isinstance(roi_spec, dict) or roi_spec.get('version') != 1:
        return []
    regions = roi_spec.get('regions')
    if not isinstance(regions, list):
        return []
    valid = []
    seen = set()
    for region in regions:
        if not isinstance(region, dict):
            continue
        name = region.get('id')
        role = region.get('role')
        bbox = region.get('bbox')
        if not isinstance(name, str) or not name or name in seen:
            continue
        if role not in ('hand_action', 'object_interaction', 'actor_action'):
            continue
        if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
            continue
        try:
            x0, y0, x1, y1 = [float(value) for value in bbox]
        except (TypeError, ValueError):
            continue
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            continue
        if (x1 - x0) < 0.025 or (y1 - y0) < 0.025:
            continue
        seen.add(name)
        normalized = {'id': name, 'role': role,
                      'bbox': [x0, y0, x1, y1],
                      'notes': str(region.get('notes') or '')[:240]}
        time_windows = region.get('time_windows')
        if time_windows is not None:
            if not isinstance(time_windows, (list, tuple)) or not time_windows:
                continue
            clean_windows = []
            valid_windows = True
            for window in time_windows:
                if not isinstance(window, (list, tuple)) or len(window) != 2:
                    valid_windows = False
                    break
                try:
                    start, end = float(window[0]), float(window[1])
                except (TypeError, ValueError):
                    valid_windows = False
                    break
                if not (0 <= start < end):
                    valid_windows = False
                    break
                clean_windows.append([start, end])
            if not valid_windows:
                continue
            normalized['time_windows'] = clean_windows
        valid.append(normalized)
    return valid


def analyze_action_rois(frames, roi_spec, action_windows=None, *, video_sha256=None,
                        output_size=128, changed_ratio_threshold=0.08,
                        mean_delta_threshold=6.0, minimum_active_pairs=2):
    """Measure changes inside explicitly-authored regions across adjacent frames.

    Missing/invalid ROIs, decoding problems, or insufficient frames fail closed:
    `available=False`, `strong_local_motion=False`. This function never returns
    a semantic action pass/fail decision.
    """
    result = {
        'method': 'storyboard-authored-roi-delta-v2-median-luminance-compensated',
        'available': False,
        'roi_source': (roi_spec or {}).get('source') if isinstance(roi_spec, dict) else None,
        'video_sha256_match': None,
        'frame_size_match': None,
        'anchor_frame_match': None,
        'regions': [],
        'region_count': 0,
        'active_pair_count': 0,
        'strong_local_motion': False,
        'thresholds': {
            'output_size': int(output_size),
            'changed_ratio': float(changed_ratio_threshold),
            'changed_pixel_delta': 20,
            'mean_abs_delta': float(mean_delta_threshold),
            'minimum_active_pairs': int(minimum_active_pairs),
        },
        'interpretation': 'motion_inside_authored_roi_is_not_proof_of_story_action',
    }
    regions = validate_action_rois(roi_spec)
    if not regions:
        result['error'] = 'no_valid_authored_roi'
        return result
    expected_hash = (roi_spec or {}).get('video_sha256') if isinstance(roi_spec, dict) else None
    if expected_hash and (not video_sha256 or video_sha256 != expected_hash):
        result['video_sha256_match'] = False
        result['error'] = 'roi_video_sha256_missing_or_mismatch'
        return result
    result['video_sha256_match'] = True if expected_hash else None
    try:
        import io
        import hashlib
        import numpy as np
        from PIL import Image
        prepared = []
        frame_hashes = []
        for frame in frames:
            raw = frame.get('bytes')
            if not raw:
                continue
            timestamp = float(frame.get('time_seconds'))
            image = Image.open(io.BytesIO(raw)).convert('L')
            prepared.append((timestamp, image.copy()))
            frame_hashes.append((timestamp, hashlib.sha256(raw).hexdigest()))
        if len(prepared) < 2:
            result['error'] = 'insufficient_frames'
            return result
        expected_size = (roi_spec or {}).get('frame_size') if isinstance(roi_spec, dict) else None
        actual_size = list(prepared[0][1].size)
        if any(list(image.size) != actual_size for _, image in prepared):
            result['error'] = 'inconsistent_frame_sizes'
            return result
        if expected_size and list(expected_size) != actual_size:
            result['frame_size_match'] = False
            result['error'] = 'roi_frame_size_mismatch'
            return result
        result['frame_size_match'] = True if expected_size else None
        prepared.sort(key=lambda item: item[0])
        if any(prepared[i][0] >= prepared[i + 1][0] for i in range(len(prepared) - 1)):
            result['error'] = 'non_increasing_frame_timestamps'
            return result
        prepared.sort(key=lambda item: item[0])
        if any(prepared[i][0] >= prepared[i + 1][0] for i in range(len(prepared) - 1)):
            result['error'] = 'non_increasing_frame_timestamps'
            return result
        anchor = (roi_spec or {}).get('anchor_frame') if isinstance(roi_spec, dict) else None
        if anchor is not None:
            try:
                anchor_time = float(anchor.get('time_seconds'))
                anchor_hash = str(anchor.get('sha256') or '').lower()
            except (AttributeError, TypeError, ValueError):
                anchor_time, anchor_hash = None, ''
            match = next((digest for timestamp, digest in frame_hashes
                          if anchor_time is not None and abs(timestamp - anchor_time) <= 0.005), None)
            if not match or match != anchor_hash:
                result['anchor_frame_match'] = False
                result['error'] = 'roi_anchor_frame_missing_or_mismatch'
                return result
            result['anchor_frame_match'] = True
        windows = list(action_windows or [])
        region_results = []
        active_union = set()
        for region in regions:
            x0, y0, x1, y1 = region['bbox']
            crops = []
            for timestamp, image in prepared:
                width, height = image.size
                left = max(0, min(width - 1, int(round(x0 * width))))
                top = max(0, min(height - 1, int(round(y0 * height))))
                right = max(left + 1, min(width, int(round(x1 * width))))
                bottom = max(top + 1, min(height, int(round(y1 * height))))
                crop = image.crop((left, top, right, bottom)).resize(
                    (int(output_size), int(output_size)))
                crops.append((timestamp, crop))
            active = []
            region_windows = region.get('time_windows') or windows
            for pair_index, ((t0, first), (t1, second)) in enumerate(zip(crops, crops[1:])):
                midpoint = (t0 + t1) / 2.0
                if region_windows and not any(float(start) <= midpoint <= float(end)
                                              for start, end in region_windows):
                    continue
                first_array = np.asarray(first, dtype=np.int16)
                second_array = np.asarray(second, dtype=np.int16)
                # Remove the median signed luminance shift within this ROI so
                # uniform exposure/flicker changes do not masquerade as action.
                luminance_offset = float(np.median(second_array - first_array))
                residual = np.abs((second_array - first_array) - luminance_offset)
                count = int(output_size) * int(output_size)
                changed_ratio = float(np.count_nonzero(residual >= 20)) / float(count)
                mean_delta = float(residual.mean())
                if changed_ratio >= changed_ratio_threshold and mean_delta >= mean_delta_threshold:
                    row = {'pair_index': pair_index,
                           'start_seconds': round(t0, 3),
                           'end_seconds': round(t1, 3),
                           'changed_ratio': round(changed_ratio, 4),
                           'mean_abs_delta': round(mean_delta, 3),
                           'median_luminance_offset': round(luminance_offset, 3)}
                    active.append(row)
                    active_union.add(pair_index)
            region_results.append({**region,
                                   'active_pair_count': len(active),
                                   'strong_local_motion': len(active) >= minimum_active_pairs,
                                   'active_pairs': active})
        result.update({
            'available': True,
            'regions': region_results,
            'region_count': len(region_results),
            'active_pair_count': len(active_union),
            'strong_local_motion': any(x['strong_local_motion'] for x in region_results),
        })
        return result
    except Exception:
        result['error'] = 'roi_decode_or_analysis_failed'
        return result
