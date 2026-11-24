"""Versioned, shot-scoped ROI manifest validation and motion-analyzer adapter.

This validates authored annotations; it does not detect subjects or infer action.
"""
from __future__ import annotations

import copy
import re

SCHEMA = 'shot_roi_manifest.v1'
_ALLOWED_ROLES = {'actor_action', 'hand_action', 'object_interaction'}
_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')


class ShotROIManifestError(ValueError):
    pass


def _text(value, field, limit=240, required=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ShotROIManifestError(f'{field}_must_be_string')
    value = ''.join(ch for ch in value if ch in '\n\t' or ord(ch) >= 32).strip()
    if required and not value:
        raise ShotROIManifestError(f'{field}_required')
    if len(value) > limit:
        raise ShotROIManifestError(f'{field}_too_long')
    return value


def validate_shot_roi_manifest(raw, *, expected_project_id=None,
                                expected_shot_id=None,
                                expected_video_sha256=None,
                                expected_frame_size=None):
    """Return a normalized deep copy. Any identity mismatch fails closed."""
    if not isinstance(raw, dict) or raw.get('schema') != SCHEMA:
        raise ShotROIManifestError('unsupported_schema')

    project_id = _text(raw.get('project_id'), 'project_id', 80, True)
    shot_id = _text(raw.get('shot_id'), 'shot_id', 64, True)
    if not _ID.fullmatch(project_id) or not _ID.fullmatch(shot_id):
        raise ShotROIManifestError('invalid_project_or_shot_id')
    if expected_project_id is not None and project_id != expected_project_id:
        raise ShotROIManifestError('project_id_mismatch')
    if expected_shot_id is not None and shot_id != expected_shot_id:
        raise ShotROIManifestError('shot_id_mismatch')

    shot_number = raw.get('shot_number')
    if isinstance(shot_number, bool) or not isinstance(shot_number, int) or not 1 <= shot_number <= 1000:
        raise ShotROIManifestError('invalid_shot_number')

    asset = raw.get('asset')
    if not isinstance(asset, dict):
        raise ShotROIManifestError('asset_required')
    video_hash = str(asset.get('video_sha256') or '').lower()
    if not _HEX64.fullmatch(video_hash):
        raise ShotROIManifestError('invalid_video_sha256')
    if expected_video_sha256 is not None and video_hash != str(expected_video_sha256).lower():
        raise ShotROIManifestError('video_sha256_mismatch')

    duration = asset.get('video_duration_seconds')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < float(duration) <= 3600:
        raise ShotROIManifestError('invalid_video_duration')
    duration = float(duration)

    width, height = asset.get('frame_width'), asset.get('frame_height')
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (width, height)):
        raise ShotROIManifestError('invalid_frame_dimensions')
    if not (16 <= width <= 16384 and 16 <= height <= 16384):
        raise ShotROIManifestError('invalid_frame_dimensions')
    if expected_frame_size is not None and [width, height] != list(expected_frame_size):
        raise ShotROIManifestError('frame_size_mismatch')

    frame_time = asset.get('frame_timestamp_seconds')
    if isinstance(frame_time, bool) or not isinstance(frame_time, (int, float)) or not 0 <= float(frame_time) <= duration:
        raise ShotROIManifestError('invalid_frame_timestamp')
    frame_hash = str(asset.get('frame_sha256') or '').lower()
    if not _HEX64.fullmatch(frame_hash):
        raise ShotROIManifestError('invalid_frame_sha256')

    if raw.get('coordinate_system') != 'normalized_xyxy_0_1':
        raise ShotROIManifestError('unsupported_coordinate_system')

    regions = raw.get('regions')
    if not isinstance(regions, list) or not 1 <= len(regions) <= 12:
        raise ShotROIManifestError('regions_count_out_of_range')
    normalized_regions, seen = [], set()
    for index, region in enumerate(regions):
        if not isinstance(region, dict):
            raise ShotROIManifestError(f'region_{index}_invalid')
        rid = _text(region.get('id'), f'region_{index}_id', 64, True)
        if not _ID.fullmatch(rid) or rid in seen:
            raise ShotROIManifestError(f'region_{index}_id_invalid_or_duplicate')
        seen.add(rid)
        role = region.get('role')
        if role not in _ALLOWED_ROLES:
            raise ShotROIManifestError(f'region_{rid}_role_invalid')
        bbox = region.get('bbox')
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise ShotROIManifestError(f'region_{rid}_bbox_invalid')
        if any(isinstance(x, bool) for x in bbox):
            raise ShotROIManifestError(f'region_{rid}_bbox_invalid')
        try:
            x0, y0, x1, y1 = [float(x) for x in bbox]
        except (TypeError, ValueError):
            raise ShotROIManifestError(f'region_{rid}_bbox_invalid') from None
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ShotROIManifestError(f'region_{rid}_bbox_out_of_bounds')
        if x1 - x0 < 0.025 or y1 - y0 < 0.025:
            raise ShotROIManifestError(f'region_{rid}_bbox_too_small')

        window = region.get('time_window')
        if not isinstance(window, dict):
            raise ShotROIManifestError(f'region_{rid}_time_window_required')
        start, end = window.get('start_seconds'), window.get('end_seconds')
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                or not 0 <= float(start) < float(end) <= duration):
            raise ShotROIManifestError(f'region_{rid}_time_window_invalid')

        normalized_regions.append({
            'id': rid,
            'role': role,
            'target': _text(region.get('target'), f'region_{rid}_target', 100, True),
            'bbox': [x0, y0, x1, y1],
            'time_window': {'start_seconds': float(start), 'end_seconds': float(end)},
            'expected_motion': _text(region.get('expected_motion'), f'region_{rid}_expected_motion', 240, True),
            'notes': _text(region.get('notes'), f'region_{rid}_notes', 240),
        })

    authoring = raw.get('authoring')
    if not isinstance(authoring, dict) or authoring.get('method') != 'manual_canvas':
        raise ShotROIManifestError('authoring_method_invalid')
    author = _text(authoring.get('author'), 'author', 80)
    created_at = _text(authoring.get('created_at'), 'created_at', 40, True)
    fingerprint = _text(raw.get('plan_fingerprint'), 'plan_fingerprint', 64)
    if fingerprint and not _HEX64.fullmatch(fingerprint.lower()):
        raise ShotROIManifestError('invalid_plan_fingerprint')

    return {
        'schema': SCHEMA,
        'project_id': project_id,
        'plan_id': _text(raw.get('plan_id'), 'plan_id', 100),
        'plan_fingerprint': fingerprint.lower(),
        'shot_id': shot_id,
        'shot_number': shot_number,
        'coordinate_system': 'normalized_xyxy_0_1',
        'asset': {
            'video_sha256': video_hash,
            'video_duration_seconds': duration,
            'frame_width': width,
            'frame_height': height,
            'frame_timestamp_seconds': float(frame_time),
            'frame_sha256': frame_hash,
        },
        'authoring': {'method': 'manual_canvas', 'author': author, 'created_at': created_at},
        'regions': normalized_regions,
    }


def to_motion_analyzer_spec(manifest, **expected):
    """Translate a validated shot manifest into action_roi_motion input."""
    normalized = validate_shot_roi_manifest(manifest, **expected)
    return {
        'version': 1,
        'source': 'shot_roi_manifest.v1:manual_canvas',
        'video_sha256': normalized['asset']['video_sha256'],
        'frame_size': [normalized['asset']['frame_width'], normalized['asset']['frame_height']],
        'anchor_frame': {
            'time_seconds': normalized['asset']['frame_timestamp_seconds'],
            'sha256': normalized['asset']['frame_sha256'],
        },
        'regions': [
            {
                'id': region['id'],
                'role': region['role'],
                'bbox': list(region['bbox']),
                'notes': region['target'] + ': ' + region['expected_motion'],
                'time_windows': [[region['time_window']['start_seconds'],
                                  region['time_window']['end_seconds']]],
            }
            for region in normalized['regions']
        ],
    }
