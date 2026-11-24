"""Compile the P7 action graph into legacy workbench projections."""
from __future__ import annotations
import copy
from .ir import adapt_legacy_plan, stable_fingerprint

def compile_ir(ir: dict) -> dict:
    """Return a compiled legacy-compatible plan; never mutates the supplied IR."""
    result = copy.deepcopy(ir.get("source_plan") or {})
    source_shots = result.get("shots") if isinstance(result.get("shots"), list) else []
    shots_by_number = {}
    for index, shot in enumerate(source_shots):
        if isinstance(shot, dict):
            try: number = int(shot.get("shot_number", index + 1))
            except (TypeError, ValueError): number = index + 1
            shots_by_number[number] = shot
    if "entity_registry" in ir:
        result["entity_registry"] = copy.deepcopy(ir.get("entity_registry") or [])
    for ir_shot in ir.get("shots", []):
        if not isinstance(ir_shot, dict):
            continue
        number = int(ir_shot.get("shot_number", 0))
        shot = shots_by_number.get(number)
        if shot is None:
            continue
        compiled_beats = []
        action_steps = []
        schedule = []
        for action in ir_shot.get("actions", []):
            if not isinstance(action, dict):
                continue
            row = copy.deepcopy(action.get("source_extensions") or {})
            row.update({
                "beat_id": action.get("beat_id"),
                "start_seconds": action.get("start_seconds"),
                "end_seconds": action.get("end_seconds"),
                "subject": action.get("subject", ""),
                "action": action.get("action", ""),
                "object": action.get("object", ""),
                "visible_result": action.get("visible_result", ""),
                "world_state_delta": action.get("world_state_delta", ""),
            })
            if action.get("participant_ids") is not None:
                row["participant_ids"] = copy.deepcopy(action["participant_ids"])
            if action.get("hand_tool_state") is not None:
                row["hand_tool_state"] = copy.deepcopy(action["hand_tool_state"])
            if action.get("presence_events"):
                row["presence_events"] = copy.deepcopy(action["presence_events"])
            if action.get("operations"):
                row["operations"] = copy.deepcopy(action["operations"])
            compiled_beats.append(row)
            action_steps.append(str(action.get("action") or ""))
            schedule.append({
                "beat_id": action.get("beat_id"),
                "start_seconds": action.get("start_seconds"),
                "end_seconds": action.get("end_seconds"),
                "action": str(action.get("action") or ""),
            })
        shot["action_beats"] = compiled_beats
        shot["action_steps"] = action_steps
        shot["beat_schedule"] = schedule
        camera = ir_shot.get("camera") if isinstance(ir_shot.get("camera"), dict) else {}
        if camera.get("move_type") is not None:
            shot["camera_move_type"] = camera["move_type"]
        if camera.get("position") is not None:
            shot["camera_position"] = camera["position"]
        if camera.get("movement") is not None:
            shot["camera_movement"] = camera["movement"]
        if camera.get("framing") is not None:
            shot["framing"] = camera["framing"]
        if camera.get("composition") is not None:
            shot["composition"] = camera["composition"]
        if camera.get("coverage") is not None:
            shot["camera_coverage"] = copy.deepcopy(camera["coverage"])
    result["p7_compiler"] = {
        "ir_version": ir.get("ir_version"),
        "project_id": ir.get("project_id"),
        "source_fingerprint": ir.get("source_fingerprint"),
        "compiled_fingerprint": stable_fingerprint({"shots": result.get("shots")}),
        "action_beats_are_source_of_truth": True,
        "action_steps_and_beat_schedule": "derived_read_only_projections",
    }
    return result

def compile_plan(plan: dict) -> dict:
    """Convenience adapter for callers that hold a legacy plan."""
    return compile_ir(adapt_legacy_plan(plan))
