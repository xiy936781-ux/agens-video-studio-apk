"""Deterministic P7 checks for event timelines, per-actor continuity and camera semantics."""
from __future__ import annotations
import math
import re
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
_PIVOT_PATTERN = re.compile(r"(?:但是|然而|不过|而是|改为|改成|转而|反而|但|却)")
_LEADING_PIVOT_PREFIX = re.compile(r"^\s*(?:但是|然而|不过|而是|改为|改成|转而|反而|但|却)")
_NEGATION_PREFIX_PATTERN = re.compile(
    r"(?:不要|不能|不应|不再|无|没有|未|禁止|不得|避免|不会|并非)"
    r"(?:任何)?(?:摄影机|摄像机|镜头|机位)?"
    r"(?:正在|进行|出现|执行|采用|使用|移动|运动|位移)?$"
)
_CAMERA_SUBJECT_TOKENS = ("镜头", "摄影机", "摄像机", "机位", "运镜", "画面")
_ACTOR_SUBJECT_TOKENS = ("人物", "角色", "演员", "主角", "对方", "行人", "路人", "观众", "他", "她", "它", "众人", "大家")
_PIVOT_CONTINUATION_PREFIX = re.compile(r"^(?:随后|接着|紧接着|再|又|转而|改为|改成|反而|开始|逐步|慢慢|缓缓)")
_TOL = 1e-6

def _issue(rule_id: str, path: str, message: str, severity: str = "block", **extra: Any) -> dict:
    return {"rule_id": rule_id, "field_path": path, "severity": severity, "message": message, **extra}

def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))

def _valid_state_part(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(value.get(k), str) and value[k].strip() for k in ("before", "during", "after"))

def _split_negation_scopes(clause: str) -> list[tuple[str, bool]]:
    """Split a clause at pivot/transition markers while preserving coordinated lists (、).

    Returns list of (segment_text, is_negated_segment).
    """
    parts: list[tuple[str, bool]] = []
    pos = 0
    negated = False
    for m in _PIVOT_PATTERN.finditer(clause):
        seg = clause[pos:m.start()]
        if seg.strip():
            parts.append((seg, negated))
        negated = False
        pos = m.end()
    tail = clause[pos:]
    if tail.strip():
        parts.append((tail, negated))
    if not parts and clause.strip():
        parts.append((clause, False))
    return parts

def _is_negated(prefix: str) -> bool:
    """Recognize a camera-motion negation, including its subject/action chain.

    Keep coordinated enumerations (、) inside the scope, so phrases such as
    "无摄影机移动、变焦或切换视角" negate every listed camera operation.
    """
    cleaned = re.sub(r"[\s、，,：:；;（(\[]+$", "", prefix)
    if _NEGATION_PREFIX_PATTERN.search(cleaned):
        return True
    if re.search(r"(?:不|非)(?:曾|再|进行|发生|出现|采用|使用|执行)?$", cleaned):
        return True
    return False

def _positive_camera_mentions(text: Any, *, prompt_context: bool = False) -> list[str]:
    """Find positive camera-motion instructions, ignoring negated clauses/segments.

    Chinese coordinated negatives such as "没有推近或拉远" apply to every
    coordinated cue in that segment. Pivot markers reset negation scope and
    allow subsequent positive camera cues in the post-pivot segment to resolve
    against either their local subject or the clause/text camera subject.
    """
    value = str(text or "")
    found = []
    clauses = re.split(r"[，,。；;！？!?\n]+", value)
    prev_clause_had_camera_subject = False
    for clause in clauses:
        local_camera_subject = any(token in clause for token in _CAMERA_SUBJECT_TOKENS)
        has_explicit_actor_subject = any(token in clause for token in _ACTOR_SUBJECT_TOKENS)
        starts_with_pivot = bool(_LEADING_PIVOT_PREFIX.match(clause))
        inherit_from_prev = (
            prev_clause_had_camera_subject
            and not local_camera_subject
            and not has_explicit_actor_subject
            and (starts_with_pivot or bool(_PIVOT_CONTINUATION_PREFIX.match(clause.strip())))
        )
        clause_has_camera_subject = local_camera_subject or inherit_from_prev
        for seg, _ in _split_negation_scopes(clause):
            matches = []
            for cue in _CAMERA_CUES:
                for match in re.finditer(re.escape(cue), seg):
                    prefix = seg[max(0, match.start() - 24):match.start()]
                    if prompt_context:
                        camera_subject = (
                            any(token in prefix or token in seg[:match.start()] for token in _CAMERA_SUBJECT_TOKENS)
                            or clause_has_camera_subject
                        )
                        if not camera_subject:
                            continue
                    matches.append((match.start(), cue, prefix))
            if not matches:
                continue
            matches.sort(key=lambda row: row[0])
            first_prefix = matches[0][2]
            if _is_negated(first_prefix):
                continue
            for _, cue, _ in matches:
                if cue in ("俯拍", "仰拍") and not any(token in seg for token in ("镜头", "摄影机", "机位", "采用", "使用")):
                    continue
                found.append(cue)
        prev_clause_had_camera_subject = local_camera_subject or (
            prev_clause_had_camera_subject and not has_explicit_actor_subject
        )
    return sorted(set(found))

def _has_positive_static_claim(prompt: str) -> list[str]:
    """Detect positive static-camera claims inside a prompt, ignoring negated static phrases."""
    claims: list[str] = []
    for clause in re.split(r"[，,。；;！？!?\n]+", prompt):
        clause_has_camera_subject = any(token in clause for token in ("镜头", "摄影机", "摄像机", "机位"))
        for seg, _ in _split_negation_scopes(clause):
            if not any(term in seg for term in _STATIC_CAMERA_CUES):
                continue
            if not (clause_has_camera_subject or any(token in seg for token in ("镜头", "摄影机", "摄像机", "机位"))):
                continue
            for term in _STATIC_CAMERA_CUES:
                for match in re.finditer(re.escape(term), seg):
                    prefix = seg[max(0, match.start() - 20):match.start()]
                    if not _is_negated(prefix):
                        claims.append(seg.strip()[:80])
                        break
    return claims

def validate_ir(ir: dict, *, require_camera: bool = True, check_hand_continuity: bool = True) -> list[dict]:
    issues = []
    if not isinstance(ir, dict) or ir.get("ir_version") != "p7.director-ir.v1":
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
                                if check_hand_continuity and before is not None and after is not None and before != after:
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
            static_claims = _has_positive_static_claim(prompt)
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
                    if before is not None and after is not None and before != after:
                        issues.append(_issue("p7.hands.cross_shot_discontinuity",
                            f"shots[{shot_index}].actions[0].hand_tool_state.participants.{actor_id}.{part}",
                            "The same actor's hand/tool state must carry across adjacent shots", actor_id=actor_id,
                            expected_before=before, actual_before=after))
    return issues
