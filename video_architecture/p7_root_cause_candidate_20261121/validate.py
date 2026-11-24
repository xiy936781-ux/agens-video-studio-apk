"""Deterministic P7 checks for event timelines, per-actor continuity and camera semantics."""
from __future__ import annotations
import math
import re
import unicodedata
from typing import Any

CAMERA_MOVE_TYPES = {
    "static", "push_in", "pull_out", "pan_left", "pan_right",
    "truck_left", "truck_right", "tilt_up", "tilt_down", "follow",
}
_HAND_PARTS = ("left_hand", "right_hand", "tools")
_CAMERA_CUES = (
    "推进", "推近", "拉远", "横移", "平移", "左摇", "右摇", "上摇", "下摇", "摇镜",
    "俯摇", "仰摇", "跟拍", "跟随", "环绕", "升降", "变焦", "手持",
)
_CAMERA_TYPE_CUES = {
    "push_in": ("推进", "推近"), "pull_out": ("拉远", "后退拉开"),
    "pan_left": ("左摇", "向左摇", "向左摇镜"), "pan_right": ("右摇", "向右摇", "向右摇镜"),
    "truck_left": ("向左平移", "左横移"), "truck_right": ("向右平移", "右横移"),
    "tilt_up": ("上摇", "仰摇"), "tilt_down": ("下摇", "俯摇"),
    "follow": ("跟拍", "跟随", "伴随移动"),
}
_STATIC_CAMERA_CUES = ("固定机位", "镜头固定", "固定镜头", "摄影机静止", "镜头静止", "机位静止", "摄影机不动", "镜头不动")
_CAMERA_NEGATIONS = ("不", "无", "没有", "未", "禁止", "不得", "避免", "不会", "并非", "非")
_TOL = 1e-6

def _issue(rule_id: str, path: str, message: str, severity: str = "block", **extra: Any) -> dict:
    return {"rule_id": rule_id, "field_path": path, "severity": severity, "message": message, **extra}

def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))

def _valid_state_part(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(value.get(k), str) and value[k].strip() for k in ("before", "during", "after"))

_STATE_ALIASES = (("扶住", "托住"), ("扶稳", "托稳"), ("扶着", "托着"))
_COVERAGE_ROUTE_VISIBILITY = {"continuous", "entry_exit", "offscreen"}
_COVERAGE_FRAMING_PRIORITY = {"context", "full_body", "face", "hands", "balanced"}

def _canonical_state_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    text = re.sub(r"[\s，,。；;：:、（）()【】\[\]{}]+", "", text)
    for source, target in _STATE_ALIASES:
        text = text.replace(source, target)
    return text

def _states_match(previous_after: Any, next_before: Any) -> bool:
    # Only typography and a small, explicit high-confidence alias set are normalized.
    return _canonical_state_text(previous_after) == _canonical_state_text(next_before)

def _positive_camera_mentions(text: Any, *, prompt_context: bool = False) -> list[str]:
    """Detect positive camera movement per cue, including coordinated negatives."""
    value = str(text or "")
    found = []
    clauses = re.split(r"[，,。；;！？!?\n]+|但是|然而|不过|而是|但|却", value)
    for clause in clauses:
        for cue in _CAMERA_CUES:
            for match in re.finditer(re.escape(cue), clause):
                prefix = clause[:match.start()]
                if prompt_context and not any(x in prefix[-32:] for x in ("镜头", "摄影机", "机位", "运镜", "画面")):
                    continue
                negators = list(re.finditer(r"不|无|没有|未|禁止|不得|避免|不会|并非|非", prefix))
                if negators:
                    tail = prefix[negators[-1].end():]
                    # A correction/positive pivot ends the negative scope.
                    if not re.search(r"(?:改为|改成|转而|反而|随后|然后|同时)", tail):
                        continue
                if cue in ("俯拍", "仰拍") and not any(x in clause for x in ("镜头", "摄影机", "机位", "采用", "使用")):
                    continue
                found.append(cue)
    return sorted(set(found))

def _validate_camera_coverage(shot: dict, camera: dict, path: str, known_characters: set, actions: list) -> list[dict]:
    issues=[]; coverage=camera.get("coverage"); cpath=path+".camera.coverage"
    if not isinstance(coverage,dict):
        missing=[_issue("p7.camera.coverage_required",cpath,"Every shot requires a structured camera coverage contract")]
        route_motion=re.compile(r"从[^，。；;]{1,32}(?:到|至)[^，。；;]{1,32}|(?:步行|走到|走向|走进|走出|走入|步入|进入|离开|穿过|跨越|跨区|移动到|移动至|移至|前往|抵达|靠近)")
        actors=sorted({actor for action in actions if isinstance(action,dict) and route_motion.search(" ".join(str(action.get(k) or "") for k in ("subject","action","world_state_delta"))) for actor in (action.get("participant_ids") or []) if isinstance(actor,str)})
        if actors: missing.append(_issue("p7.camera.coverage_route_missing",cpath+".route_segments","Explicit actor movement has no camera route coverage",actor_ids=actors))
        return missing
    zones=coverage.get("visible_zone_ids")
    if not isinstance(zones,list) or not zones or any(not isinstance(x,str) or not x.strip() for x in zones) or len(set(zones))!=len(zones):
        issues.append(_issue("p7.camera.coverage_zones",cpath+".visible_zone_ids","visible_zone_ids must be a non-empty unique array")); zones=[]
    if shot.get("zone_id") and shot.get("zone_id") not in zones:
        issues.append(_issue("p7.camera.coverage_primary_zone",cpath+".visible_zone_ids","Primary shot zone must be included",zone_id=shot.get("zone_id")))
    actors=coverage.get("visible_actor_ids")
    if not isinstance(actors,list) or any(not isinstance(x,str) or not x.strip() for x in actors) or len(set(actors))!=len(actors):
        issues.append(_issue("p7.camera.coverage_actors",cpath+".visible_actor_ids","visible_actor_ids must be a unique character-ID array")); actors=[]
    offscreen=coverage.get("offscreen_actor_ids")
    if not isinstance(offscreen,list) or any(not isinstance(x,str) or not x.strip() for x in offscreen) or len(set(offscreen))!=len(offscreen):
        issues.append(_issue("p7.camera.coverage_offscreen_actors",cpath+".offscreen_actor_ids","offscreen_actor_ids must be a unique character-ID array")); offscreen=[]
    overlap=sorted(set(actors)&set(offscreen))
    if overlap: issues.append(_issue("p7.camera.coverage_actor_overlap",cpath,"A character cannot be both visible and offscreen",actor_ids=overlap))
    unknown=sorted((set(actors)|set(offscreen))-known_characters)
    if unknown: issues.append(_issue("p7.camera.coverage_unknown_actor",cpath,"Unknown camera-coverage character IDs",actor_ids=unknown))
    participants=set(); beat_ids=set()
    for action in actions:
        if isinstance(action,dict):
            beat_ids.add(action.get("beat_id"))
            if isinstance(action.get("participant_ids"),list): participants.update(x for x in action["participant_ids"] if isinstance(x,str))
    missing=sorted(participants-(set(actors)|set(offscreen)))
    if missing: issues.append(_issue("p7.camera.coverage_actor_missing",cpath+".visible_actor_ids","Every action participant needs an explicit visible or offscreen treatment",actor_ids=missing))
    if coverage.get("framing_priority") not in _COVERAGE_FRAMING_PRIORITY:
        issues.append(_issue("p7.camera.coverage_framing",cpath+".framing_priority","Declare context, full_body, face, hands or balanced"))
    note=coverage.get("geometry_note")
    if not isinstance(note,str) or len(note.strip())<20:
        issues.append(_issue("p7.camera.coverage_geometry",cpath+".geometry_note","Describe camera position, zones, occlusion and subject scale"))
    routes=coverage.get("route_segments")
    if not isinstance(routes,list):
        issues.append(_issue("p7.camera.coverage_routes",cpath+".route_segments","route_segments must be an array; use [] when no actor route exists")); routes=[]
    for i,row in enumerate(routes):
        rp=f"{cpath}.route_segments[{i}]"
        if not isinstance(row,dict): issues.append(_issue("p7.camera.coverage_route_shape",rp,"Route coverage item must be an object")); continue
        actor=row.get("actor_id"); start=row.get("from_zone_id"); end=row.get("to_zone_id"); visibility=row.get("visibility"); refs=row.get("beat_ids")
        if not isinstance(actor,str) or actor not in known_characters: issues.append(_issue("p7.camera.coverage_route_actor",rp+".actor_id","Unknown route actor"))
        if not isinstance(start,str) or not start.strip() or not isinstance(end,str) or not end.strip() or start==end: issues.append(_issue("p7.camera.coverage_route_zones",rp,"Route must identify distinct start and end zones"))
        if visibility not in _COVERAGE_ROUTE_VISIBILITY: issues.append(_issue("p7.camera.coverage_route_visibility",rp+".visibility","Use continuous, entry_exit or offscreen"))
        if not isinstance(refs,list) or not refs or any(x not in beat_ids for x in refs): issues.append(_issue("p7.camera.coverage_route_beats",rp+".beat_ids","Route must reference existing action beat IDs"))
        if visibility=="continuous":
            missing_zones=[x for x in (start,end) if x not in zones]
            if missing_zones: issues.append(_issue("p7.camera.coverage_route_not_visible",rp,"Continuous route endpoints must be in visible_zone_ids",missing_zone_ids=missing_zones))
        if visibility in ("entry_exit","offscreen") and isinstance(refs,list):
            events=[e.get("kind") for a in actions if isinstance(a,dict) and a.get("beat_id") in refs for e in (a.get("presence_events") or []) if isinstance(e,dict) and e.get("actor_id")==actor and e.get("visible") is True]
            if not ({"enter","exit"}&set(events)): issues.append(_issue("p7.camera.coverage_route_transition",rp,"Offscreen/entry-exit route needs a visible entry or exit event"))
    route_motion = re.compile(r"从[^，。；;]{1,32}(?:到|至)[^，。；;]{1,32}|(?:步行|走到|走向|走进|走出|走入|步入|进入|离开|穿过|跨越|跨区|移动到|移动至|移至|前往|抵达|靠近)")
    moving_actors=set()
    for action in actions:
        if not isinstance(action,dict): continue
        text=" ".join(str(action.get(k) or "") for k in ("subject","action","world_state_delta"))
        if route_motion.search(text) and isinstance(action.get("participant_ids"),list):
            moving_actors.update(x for x in action["participant_ids"] if isinstance(x,str))
    declared_route_actors={x.get("actor_id") for x in routes if isinstance(x,dict)}
    uncovered=sorted(moving_actors-declared_route_actors)
    if uncovered:
        issues.append(_issue("p7.camera.coverage_route_missing",cpath+".route_segments",
            "Explicit actor movement requires a camera route segment tied to action beat IDs",actor_ids=uncovered))
    for row in routes:
        if not isinstance(row,dict) or not isinstance(row.get("beat_ids"),list): continue
        actor=row.get("actor_id")
        for action in actions:
            if isinstance(action,dict) and action.get("beat_id") in row["beat_ids"]:
                ids=action.get("participant_ids")
                if isinstance(ids,list) and actor not in ids:
                    issues.append(_issue("p7.camera.coverage_route_participant",cpath+".route_segments",
                        "The route actor must participate in every referenced route beat",actor_id=actor,beat_id=action.get("beat_id")))
    return issues

def validate_ir(ir: dict, *, require_camera: bool = True, check_hand_continuity: bool = True) -> list[dict]:
    issues = []
    if not isinstance(ir, dict) or ir.get("ir_version") != "p7.director-ir.v2":
        return [_issue("p7.ir.version", "ir_version", "Unsupported P7 IR version")]
    shots = ir.get("shots")
    if not isinstance(shots, list) or not shots:
        return [_issue("p7.shots.required", "shots", "At least one shot is required")]
    seen_shot_ids = set()
    seen_shot_numbers = set()
    last_shot_number = None
    seen_beat_ids = set()
    known_characters = set()
    for character_index, character in enumerate(ir.get("characters") or []):
        if not isinstance(character, dict) or not isinstance(character.get("id"), str) or not character["id"].strip():
            issues.append(_issue("p7.character.identity", f"characters[{character_index}]", "Every canonical character needs a stable non-empty ID"))
            continue
        character_id = character["id"]
        if character_id in known_characters:
            issues.append(_issue("p7.character.duplicate", f"characters[{character_index}].id", "Character IDs must be unique", character_id=character_id))
        known_characters.add(character_id)
    entity_ids = set()
    for entity_index, entity in enumerate(ir.get("entity_registry") or []):
        if not isinstance(entity, dict):
            issues.append(_issue("p7.entity.shape", f"entity_registry[{entity_index}]", "Entity registry entries must be objects"))
            continue
        entity_id = entity.get("id") or entity.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id.strip():
            issues.append(_issue("p7.entity.identity", f"entity_registry[{entity_index}]", "Every canonical entity needs a stable non-empty ID"))
            continue
        if entity_id:
            if str(entity_id) in entity_ids:
                issues.append(_issue("p7.entity.duplicate", f"entity_registry[{entity_index}]", "Entity IDs must be unique", entity_id=str(entity_id)))
            entity_ids.add(str(entity_id))
    for shot_index, shot in enumerate(shots):
        path = f"shots[{shot_index}]"
        if not isinstance(shot, dict):
            issues.append(_issue("p7.shot.shape", path, "Shot must be an object")); continue
        shot_id = shot.get("shot_id")
        shot_number = shot.get("shot_number")
        if shot_number is not None:
            if isinstance(shot_number, bool) or not isinstance(shot_number, int) or shot_number <= 0 or shot_number in seen_shot_numbers:
                issues.append(_issue("p7.shot.order", path + ".shot_number", "Shot number must be a unique positive integer"))
            elif last_shot_number is not None and shot_number <= last_shot_number:
                issues.append(_issue("p7.shot.order", path + ".shot_number", "Shot numbers must increase in timeline order", previous=last_shot_number, actual=shot_number))
            seen_shot_numbers.add(shot_number)
            last_shot_number = shot_number
        if not isinstance(shot_id, str) or not shot_id.strip() or shot_id in seen_shot_ids:
            issues.append(_issue("p7.shot.id", path + ".shot_id", "Shot ID must be non-empty and unique"))
        else:
            seen_shot_ids.add(shot_id)
        duration = shot.get("duration_seconds")
        if not _finite(duration) or float(duration) <= 0:
            issues.append(_issue("p7.shot.duration", path + ".duration_seconds", "Shot duration must be a positive finite number")); continue
        beats = shot.get("actions")
        if not isinstance(beats, list) or not beats:
            issues.append(_issue("p7.actions.required", path + ".actions", "Each shot needs at least one atomic action")); continue
        if len(beats) > 48:
            issues.append(_issue("p7.actions.limit", path + ".actions", "Too many atomic actions for one shot; simplify the event graph")); continue
        previous_end = 0.0
        previous_participants = None
        previous_beat = None
        seen_beat_ids = set()
        for beat_index, beat in enumerate(beats):
            beat_path = f"{path}.actions[{beat_index}]"
            if not isinstance(beat, dict):
                issues.append(_issue("p7.action.shape", beat_path, "Action event must be an object")); continue
            beat_id = beat.get("beat_id")
            if not isinstance(beat_id, str) or not beat_id.strip() or beat_id in seen_beat_ids:
                issues.append(_issue("p7.action.id", beat_path + ".beat_id", "Action event IDs must be globally unique and non-empty"))
            else:
                seen_beat_ids.add(beat_id)
            start, end = beat.get("start_seconds"), beat.get("end_seconds")
            if not _finite(start) or not _finite(end):
                issues.append(_issue("p7.timeline.missing_time", beat_path, "Each atomic action needs explicit start/end time; P7 never guesses durations")); continue
            start, end = float(start), float(end)
            if start < -_TOL or end > float(duration) + _TOL or end - start <= _TOL:
                issues.append(_issue("p7.timeline.range", beat_path, "Action time window is outside shot duration or has zero length"))
            if not math.isclose(start, previous_end, abs_tol=_TOL, rel_tol=0):
                issues.append(_issue("p7.timeline.gap_overlap", beat_path, "Action events must be contiguous and non-overlapping", expected_start=previous_end, actual_start=start))
            previous_end = end
            for field in ("subject", "action", "object", "visible_result", "world_state_delta"):
                if not isinstance(beat.get(field), str) or not beat[field].strip():
                    issues.append(_issue("p7.action.field", beat_path + "." + field, f"Action event requires {field}"))
            participants = beat.get("participant_ids")
            current_participants = None
            hand_state = beat.get("hand_tool_state")
            if participants is not None:
                if (not isinstance(participants, list) or
                    any(not isinstance(x, str) or not x.strip() for x in participants) or
                    len(set(participants)) != len(participants)):
                    issues.append(_issue("p7.participants.shape", beat_path + ".participant_ids", "participant_ids must be a unique array of stable character IDs"))
                else:
                    current_participants = set(participants)
                    if known_characters and not current_participants.issubset(known_characters):
                        issues.append(_issue("p7.participants.unknown", beat_path + ".participant_ids", "Action references a character absent from the canonical cast"))
                    actor_map = hand_state.get("participants") if isinstance(hand_state, dict) else None
                    if not isinstance(actor_map, dict) or set(actor_map) != current_participants:
                        issues.append(_issue("p7.hands.participant_map", beat_path + ".hand_tool_state.participants", "Hand/tool state keys must exactly match this action's participants"))
                    elif current_participants:
                        for actor_id in sorted(current_participants):
                            actor = actor_map.get(actor_id)
                            if not isinstance(actor, dict):
                                issues.append(_issue("p7.hands.actor", beat_path, f"Missing hand/tool state for {actor_id}")); continue
                            for part in _HAND_PARTS:
                                if not _valid_state_part(actor.get(part)):
                                    issues.append(_issue("p7.hands.shape", f"{beat_path}.hand_tool_state.participants.{actor_id}.{part}", "Each hand/tool state needs non-empty before/during/after"))
                    if previous_participants is not None and previous_beat is not None and isinstance(actor_map, dict):
                        prior_map = (previous_beat.get("hand_tool_state") or {}).get("participants", {})
                        if not isinstance(prior_map, dict): prior_map = {}
                        shared = previous_participants & current_participants
                        for actor_id in sorted(shared):
                            prior_actor = prior_map.get(actor_id, {})
                            next_actor = actor_map.get(actor_id, {})
                            for part in _HAND_PARTS:
                                before = (prior_actor.get(part) or {}).get("after") if isinstance(prior_actor, dict) else None
                                after = (next_actor.get(part) or {}).get("before") if isinstance(next_actor, dict) else None
                                if check_hand_continuity and before is not None and after is not None and not _states_match(before, after):
                                    issues.append(_issue("p7.hands.discontinuity", f"{beat_path}.hand_tool_state.participants.{actor_id}.{part}", "The same actor's state must carry across adjacent actions", actor_id=actor_id, expected_before=before, actual_before=after))
                    previous_participants = current_participants
                    previous_beat = beat
            else:
                # Legacy single-actor projects may retain the compact hand-state shape.
                if len(known_characters) > 1:
                    issues.append(_issue("p7.participants.required", beat_path + ".participant_ids", "Multi-character actions must identify their actual participants"))
                if isinstance(hand_state, dict) and "participants" not in hand_state:
                    for part in _HAND_PARTS:
                        if not _valid_state_part(hand_state.get(part)):
                            issues.append(_issue("p7.hands.shape", beat_path + ".hand_tool_state." + part, "Legacy single-actor hand/tool state is incomplete"))
            presence_events = beat.get("presence_events") or []
            if not isinstance(presence_events, list):
                issues.append(_issue("p7.presence.shape", beat_path + ".presence_events", "presence_events must be an array"))
            else:
                for event_index, event in enumerate(presence_events):
                    epath = f"{beat_path}.presence_events[{event_index}]"
                    if not isinstance(event, dict) or event.get("kind") not in ("enter", "exit") or event.get("visible") is not True or not str(event.get("route") or "").strip():
                        issues.append(_issue("p7.presence.evidence", epath, "Physical entry/exit events require kind, visible=true and an explicit route"))
                    elif current_participants is not None and event.get("actor_id") not in current_participants:
                        issues.append(_issue("p7.presence.participant", epath, "Presence event actor must participate in that action"))
        if previous_end is not None and not math.isclose(previous_end, float(duration), abs_tol=_TOL, rel_tol=0):
            issues.append(_issue("p7.timeline.coverage", path + ".actions", "Action events must cover the entire shot duration", expected_end=float(duration), actual_end=previous_end))
        if not require_camera:
            continue
        for spatial_field in ("scene_id", "zone_id"):
            if not isinstance(shot.get(spatial_field), str) or not shot[spatial_field].strip():
                issues.append(_issue("p7.spatial.required", path + "." + spatial_field, f"A canonical {spatial_field} is required"))
        for state_field in ("state_contract", "world_state_before", "world_state_after"):
            if not isinstance(shot.get(state_field), dict):
                issues.append(_issue("p7.state_contract.required", path + "." + state_field, f"Structured {state_field} is required"))
        if shot_index > 0 and not str(shot.get("route_from_previous") or "").strip():
            issues.append(_issue("p7.route.required", path + ".route_from_previous", "Every cut must explicitly describe entity continuity or a visible physical route"))
        camera = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
        issues.extend(_validate_camera_coverage(shot, camera, path, known_characters, beats))
        move_type = camera.get("move_type")
        if move_type not in CAMERA_MOVE_TYPES:
            issues.append(_issue("p7.camera.type", path + ".camera.move_type", "A valid structured camera move_type is required"))
        movement = str(camera.get("movement") or "")
        prompt = str(camera.get("visual_prompt") or "")
        positive = _positive_camera_mentions(movement) + _positive_camera_mentions(prompt, prompt_context=True)
        if move_type == "static":
            if positive:
                issues.append(_issue("p7.camera.conflict", path + ".camera", "Static camera conflicts with a positive camera-motion instruction", cues=sorted(set(positive))))
        elif move_type in CAMERA_MOVE_TYPES:
            if not movement.strip():
                issues.append(_issue("p7.camera.movement_missing", path + ".camera.movement", "A moving camera requires an explicit movement path"))
            expected = _CAMERA_TYPE_CUES.get(move_type, ())
            incompatible = [cue for cue in positive if not any(expected_cue in cue or cue in expected_cue for expected_cue in expected)]
            if incompatible:
                issues.append(_issue("p7.camera.motion_type_mismatch", path + ".camera", "Camera movement text conflicts with the structured move_type", move_type=move_type, cues=sorted(set(incompatible))))
            static_claims = []
            for clause in re.split(r"[，,。；;！？!?\n]+|但是|然而|不过|而是", prompt):
                if any(term in clause for term in _STATIC_CAMERA_CUES) and not re.search(r"(?:不|无|没有|未|禁止|不得|避免|不会|并非|非)(?:任何|摄影机|镜头|机位)?$", clause.split("镜头")[-1].split("摄影机")[-1].split("机位")[-1]):
                    if any(token in clause for token in ("镜头", "摄影机", "机位")):
                        static_claims.append(clause[:80])
            if static_claims:
                issues.append(_issue("p7.camera.static_conflict", path + ".camera.visual_prompt", "Moving camera enum conflicts with a positive static-camera claim", claims=static_claims))
    if check_hand_continuity and require_camera:
        for shot_index in range(1, len(shots)):
            previous = shots[shot_index - 1] if isinstance(shots[shot_index - 1], dict) else {}
            current = shots[shot_index] if isinstance(shots[shot_index], dict) else {}
            previous_actions = previous.get("actions") if isinstance(previous.get("actions"), list) else []
            current_actions = current.get("actions") if isinstance(current.get("actions"), list) else []
            if not previous_actions or not current_actions:
                continue
            last = previous_actions[-1] if isinstance(previous_actions[-1], dict) else {}
            first = current_actions[0] if isinstance(current_actions[0], dict) else {}
            last_ids = last.get("participant_ids")
            first_ids = first.get("participant_ids")
            if not isinstance(last_ids, list) or not isinstance(first_ids, list):
                continue
            shared = set(last_ids) & set(first_ids)
            previous_map = (last.get("hand_tool_state") or {}).get("participants", {})
            current_map = (first.get("hand_tool_state") or {}).get("participants", {})
            for actor_id in sorted(shared):
                for part in _HAND_PARTS:
                    before = ((previous_map.get(actor_id) or {}).get(part) or {}).get("after") if isinstance(previous_map, dict) else None
                    after = ((current_map.get(actor_id) or {}).get(part) or {}).get("before") if isinstance(current_map, dict) else None
                    if before is not None and after is not None and not _states_match(before, after):
                        issues.append(_issue("p7.hands.cross_shot_discontinuity",
                            f"shots[{shot_index}].actions[0].hand_tool_state.participants.{actor_id}.{part}",
                            "The same actor's hand/tool state must carry across adjacent shots", actor_id=actor_id,
                            expected_before=before, actual_before=after))
    return issues
