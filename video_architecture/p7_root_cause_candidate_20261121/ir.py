"""Canonical action/camera intermediate representation shared by director roles.

The existing project model remains authoritative for story/entities/world state.
P7 only normalizes the shot-level action graph and camera contract, preserving
all unrelated legacy fields as pass-through data.
"""
from __future__ import annotations
import copy
import hashlib
import json
import math
from typing import Any

IR_VERSION = "p7.director-ir.v2"

def stable_fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))

def canonicalize_entity_registry(records: Any) -> list:
    """Merge complementary metadata for one ID; preserve contradictory definitions."""
    if not isinstance(records, list):
        return []
    result = []
    first_index_by_id = {}
    for row in records:
        copied = copy.deepcopy(row)
        if not isinstance(copied, dict):
            result.append(copied)
            continue
        identity = copied.get("id") or copied.get("entity_id")
        if not identity:
            result.append(copied)
            continue
        identity = str(identity)
        first_index = first_index_by_id.get(identity)
        if first_index is None:
            first_index_by_id[identity] = len(result)
            result.append(copied)
            continue
        canonical = result[first_index]
        if not isinstance(canonical, dict):
            result.append(copied)
            continue
        # Fields from different roles (e.g. category vs role) are compatible.
        # A disagreement on any shared field remains duplicated so validation
        # can block rather than silently choose one definition.
        conflicts = [key for key in canonical.keys() & copied.keys()
                     if canonical[key] != copied[key]]
        if conflicts:
            result.append(copied)
            continue
        for key, value in copied.items():
            canonical.setdefault(key, value)
    return result

def _shot_number(shot: dict, index: int) -> int:
    value = shot.get("shot_number", index + 1)
    try:
        return int(value)
    except (TypeError, ValueError):
        return index + 1

def adapt_legacy_plan(plan: dict) -> dict:
    """Read a legacy storyboard into the P7 IR without changing the source.

    `action_beats` are the canonical action events. `action_steps` and
    `beat_schedule` are legacy projections; they are never independent facts.
    Missing timing is kept missing and becomes a validation issue rather than
    being guessed or evenly distributed.
    """
    if not isinstance(plan, dict):
        raise ValueError("p7.source_plan_must_be_object")
    source = copy.deepcopy(plan)
    target_seconds = source.get("target_seconds")
    segment_default = source.get("segment_seconds", 10)
    shots_in = source.get("shots") if isinstance(source.get("shots"), list) else []
    project_identity = source.get("project_id") or source.get("task_id") or source.get("fingerprint")
    if not project_identity:
        project_identity = stable_fingerprint({"title": source.get("title"), "source_prompt": source.get("source_prompt"), "target_seconds": target_seconds})[:16]
    shots = []
    for index, shot in enumerate(shots_in):
        if not isinstance(shot, dict):
            shots.append({"shot_id": f"shot-{index+1:02d}", "duration_seconds": segment_default, "actions": [], "source_index": index})
            continue
        number = _shot_number(shot, index)
        shot_id = str(shot.get("shot_id") or shot.get("id") or f"shot-{number:02d}")
        duration = shot.get("duration_seconds", segment_default)
        legacy_beats = shot.get("action_beats") if isinstance(shot.get("action_beats"), list) else []
        legacy_steps = shot.get("action_steps") if isinstance(shot.get("action_steps"), list) else []
        legacy_schedule = shot.get("beat_schedule") if isinstance(shot.get("beat_schedule"), list) else []
        action_rows = legacy_beats if legacy_beats else [{} for _ in legacy_steps]
        if not action_rows and legacy_steps:
            action_rows = [{} for _ in legacy_steps]
        actions = []
        for beat_index, beat in enumerate(action_rows):
            beat = beat if isinstance(beat, dict) else {}
            schedule = legacy_schedule[beat_index] if beat_index < len(legacy_schedule) and isinstance(legacy_schedule[beat_index], dict) else {}
            action_text = beat.get("action")
            if not isinstance(action_text, str) or not action_text.strip():
                action_text = legacy_steps[beat_index] if beat_index < len(legacy_steps) else ""
            start = beat.get("start_seconds", schedule.get("start_seconds"))
            end = beat.get("end_seconds", schedule.get("end_seconds"))
            participants = beat.get("participant_ids")
            if participants is not None and not isinstance(participants, list):
                participants = participants
            hand_state = beat.get("hand_tool_state")
            actions.append({
                "beat_id": str(beat.get("beat_id") or f"{shot_id}.beat-{beat_index+1:03d}"),
                "start_seconds": start if _finite_number(start) else None,
                "end_seconds": end if _finite_number(end) else None,
                "subject": beat.get("subject", ""),
                "action": action_text,
                "object": beat.get("object", ""),
                "visible_result": beat.get("visible_result", ""),
                "world_state_delta": beat.get("world_state_delta", ""),
                "participant_ids": copy.deepcopy(participants),
                "hand_tool_state": copy.deepcopy(hand_state),
                "presence_events": copy.deepcopy(beat.get("presence_events") or []),
                "operations": copy.deepcopy(beat.get("operations") or []),
                "source_extensions": {k: copy.deepcopy(v) for k, v in beat.items() if k not in {
                    "beat_id", "start_seconds", "end_seconds", "subject", "action", "object",
                    "visible_result", "world_state_delta", "participant_ids", "hand_tool_state",
                    "presence_events", "operations"}},
            })
        camera_type = shot.get("camera_move_type")
        camera = {
            "move_type": camera_type,
            "position": shot.get("camera_position"),
            "movement": shot.get("camera_movement"),
            "framing": shot.get("framing"),
            "composition": shot.get("composition"),
            "visual_prompt": shot.get("visual_prompt"),
            "coverage": copy.deepcopy(shot.get("camera_coverage")),
        }
        shots.append({
            "shot_id": shot_id,
            "shot_number": number,
            "duration_seconds": duration,
            "actions": actions,
            "camera": camera,
            "location": shot.get("location"),
            "scene_id": shot.get("scene_id"),
            "zone_id": shot.get("zone_id"),
            "route_from_previous": shot.get("route_from_previous"),
            "opening_state": copy.deepcopy(shot.get("opening_state")),
            "closing_state": copy.deepcopy(shot.get("closing_state")),
            "world_state_before": copy.deepcopy(shot.get("world_state_before")),
            "world_state_after": copy.deepcopy(shot.get("world_state_after")),
            "state_contract": copy.deepcopy(shot.get("state_contract")),
            "source_extensions": {k: copy.deepcopy(v) for k, v in shot.items() if k not in {
                "shot_id", "id", "shot_number", "duration_seconds", "action_beats", "action_steps",
                "beat_schedule", "camera_move_type", "camera_position", "camera_movement", "framing",
                "composition", "visual_prompt", "camera_coverage", "location", "scene_id", "zone_id", "route_from_previous",
                "opening_state", "closing_state", "world_state_before", "world_state_after", "state_contract"}},
        })
    return {
        "ir_version": IR_VERSION,
        "project_id": str(project_identity),
        "target_seconds": target_seconds,
        "segment_seconds": segment_default,
        "characters": copy.deepcopy(source.get("characters") or []),
        "entity_registry": canonicalize_entity_registry(source.get("entity_registry") or []),
        "scene_bible": copy.deepcopy(source.get("scene_bible") or (source.get("story_bible") or {}).get("scene_bible") or []),
        "world_state_ledger": copy.deepcopy(source.get("world_state_ledger") or []),
        "visual_bible": copy.deepcopy(source.get("visual_bible") or (source.get("story_bible") or {}).get("visual_bible") or {}),
        "story_bible": copy.deepcopy(source.get("story_bible") or {}),
        "screenplay": copy.deepcopy(source.get("screenplay") or {}),
        "shots": shots,
        "source_fingerprint": stable_fingerprint(source),
        "source_plan": source,
    }
