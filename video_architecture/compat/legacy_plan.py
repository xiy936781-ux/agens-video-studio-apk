"""Translate legacy storyboard dictionaries into the canonical P0 project shape.

No model calls, implicit timing guesses, array-index identities, or writes occur.
The caller supplies a stable project ID and provenance timestamp.
"""
from __future__ import annotations
import copy
import hashlib
import re
from typing import Any

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]{0,127}$")

class LegacyPlanError(ValueError):
    pass

def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""

def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise LegacyPlanError(f"invalid_{field}")
    return float(value)

def _stable_id(prefix: str, source: str) -> str:
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"

def _refs(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in value):
        raise LegacyPlanError(f"invalid_{field}")
    return list(dict.fromkeys(value))

def _beats(shot: dict[str, Any], shot_id: str) -> list[dict[str, Any]]:
    source = shot.get("action_beats") or shot.get("action_steps")
    if not isinstance(source, list) or not source:
        raise LegacyPlanError("shot_has_no_action_beats")
    result = []
    seen = set()
    generated_counts: dict[str, int] = {}
    for order, item in enumerate(source):
        if isinstance(item, dict):
            action = "；".join(filter(None, (_text(item.get(k)) for k in ("subject", "action", "object", "visible_result"))))
            start, end = item.get("start_seconds"), item.get("end_seconds")
            if (start is None) != (end is None):
                raise LegacyPlanError("incomplete_beat_timing")
            if start is not None:
                if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or start < 0 or end <= start:
                    raise LegacyPlanError("invalid_beat_timing")
            before = item.get("state_before") or item.get("world_state_before")
            after = item.get("state_after") or item.get("world_state_after")
            state_transition = item.get("state_transition") or item.get("hand_tool_state")
            visible = _text(item.get("visible_result") or item.get("world_state_delta"))
        elif isinstance(item, str):
            action, start, end, before, after, state_transition, visible = item.strip(), None, None, None, None, None, ""
        else:
            raise LegacyPlanError("invalid_action_beat")
        if not action:
            raise LegacyPlanError("empty_action_beat")
        beat_id = _text(item.get("beat_id") or item.get("id")) if isinstance(item, dict) else ""
        if not beat_id:
            base = _stable_id("beat", shot_id + "|" + action)
            generated_counts[base] = generated_counts.get(base, 0) + 1
            beat_id = base if generated_counts[base] == 1 else f"{base}_{generated_counts[base]}"
        if not _ID.fullmatch(beat_id) or beat_id in seen:
            raise LegacyPlanError("invalid_or_duplicate_beat_id")
        seen.add(beat_id)
        result.append({
            "id": beat_id, "order": order, "start_seconds": start, "end_seconds": end,
            "action": action, "state_before": before, "state_after": after,
            "state_transition": state_transition, "visible_result": visible,
        })
    return result

def legacy_plan_to_project(plan: dict[str, Any], *, project_id: str,
                            created_at: str, created_by: str = "legacy_plan_adapter") -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise LegacyPlanError("invalid_legacy_plan")
    if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
        raise LegacyPlanError("invalid_project_id")
    if not _text(created_at) or not _text(created_by):
        raise LegacyPlanError("missing_provenance")
    source_shots = plan.get("shots")
    if not isinstance(source_shots, list) or not source_shots:
        raise LegacyPlanError("legacy_plan_has_no_shots")

    entities = []
    seen_entity_ids = set()
    for index, row in enumerate(plan.get("characters") or []):
        if not isinstance(row, dict):
            raise LegacyPlanError("invalid_character")
        name = _text(row.get("name"))
        if not name:
            raise LegacyPlanError("character_missing_name")
        entity_id = _text(row.get("id")) or _stable_id("character", name)
        if not _ID.fullmatch(entity_id) or entity_id in seen_entity_ids:
            raise LegacyPlanError("invalid_or_duplicate_character_id")
        seen_entity_ids.add(entity_id)
        entities.append({"id": entity_id, "type": "character", "name": name,
                         "attributes": {k: row[k] for k in ("appearance", "wardrobe", "continuity_rules") if k in row}})

    seen_shot_ids = set()
    scene_runs = []
    previous_scene_key = None
    scene_occurrences: dict[str, int] = {}
    total = 0.0
    for order, row in enumerate(source_shots):
        if not isinstance(row, dict):
            raise LegacyPlanError("invalid_legacy_shot")
        number = row.get("shot_number")
        if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
            raise LegacyPlanError("invalid_legacy_shot_number")
        shot_id = _text(row.get("shot_id"))
        if not shot_id:
            if number is None:
                raise LegacyPlanError("legacy_shot_number_required_for_identity")
            shot_id = f"shot_{number:04d}"
        if not _ID.fullmatch(shot_id) or shot_id in seen_shot_ids:
            raise LegacyPlanError("invalid_or_duplicate_shot_id")
        seen_shot_ids.add(shot_id)
        duration = _number(row.get("duration_seconds"), "shot_duration")
        total += duration

        physical_scene = _text(row.get("scene_id") or row.get("location") or "unspecified")
        if physical_scene != previous_scene_key:
            occurrence = scene_occurrences.get(physical_scene, 0) + 1
            scene_occurrences[physical_scene] = occurrence
            scene_id = f"scene_{hashlib.sha256(physical_scene.encode('utf-8')).hexdigest()[:10]}_{occurrence:02d}"
            scene_runs.append({"id": scene_id, "order": len(scene_runs),
                               "location": _text(row.get("location")) or None,
                               "shots": [], "extensions": {"legacy_scene_key": physical_scene}})
        previous_scene_key = physical_scene

        camera_keys = ("camera_position", "camera_move_type", "camera_movement", "framing", "composition", "lighting")
        camera = {k: row[k] for k in camera_keys if k in row} or None
        continuity_keys = ("state_contract", "world_state_before", "world_state_after", "route_from_previous", "opening_state", "closing_state", "transition_to_next")
        continuity = {k: row[k] for k in continuity_keys if k in row} or None
        shot = {
            "id": shot_id, "order": order, "duration_seconds": duration,
            "story_purpose": _text(row.get("dramatic_purpose")),
            "visual_prompt": _text(row.get("visual_prompt")), "camera": camera,
            "audio": ({"sound_notes": row.get("sound_notes")} if row.get("sound_notes") is not None else None),
            "entity_refs": _refs(row.get("entity_refs"), "entity_refs"),
            "asset_refs": _refs(row.get("asset_refs"), "asset_refs"),
            "beats": _beats(row, shot_id), "continuity": continuity,
            "extensions": {"legacy_shot_number": number, "legacy_story_beat_ids": copy.deepcopy(row.get("story_beat_ids") or [])},
        }
        scene_runs[-1]["shots"].append(shot)

    target = plan.get("target_seconds")
    if target is None:
        target = total
    else:
        target = _number(target, "project_duration")
        if abs(target - total) > 1e-6:
            raise LegacyPlanError("project_duration_does_not_match_shot_sum")
    title = _text(plan.get("title")) or "Untitled video project"
    project = {
        "schema_version": 1, "project_id": project_id, "title": title,
        "description": _text(plan.get("story_summary")), "genre": (_text(plan.get("genre")) or None),
        "duration_seconds": target,
        "sequences": [{"id": "sequence_main", "order": 0, "duration_seconds": total, "scenes": scene_runs}],
        "entities": entities, "assets": [],
        "provenance": {"created_by": created_by, "created_at": created_at,
                       "source_brief": _text(plan.get("source_prompt") or plan.get("story_summary"))},
        "extensions": {"urn:termux-ai-video-studio:legacy-storyboard": {
            k: copy.deepcopy(plan[k]) for k in ("visual_bible", "world_state_ledger", "entity_registry", "preflight") if k in plan
        }},
    }
    return project
