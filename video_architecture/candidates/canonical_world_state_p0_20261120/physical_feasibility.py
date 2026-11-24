"""P3 evidence-gated symbolic physical feasibility checks; offline/shadow only."""
from __future__ import annotations
from canonical_world_state import issue, validate_fact_registry

SOURCES = {"user_brief", "approved_user_input", "creative_brief", "approved_story_bible", "measured"}
RELATIONS = {"touch", "support", "grip"}

def rows(x): return x if isinstance(x, list) else []
def positive(x): return isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0
def nonnegative(x): return isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0
def evidence(x): return x.get("visible") is True and isinstance(x.get("evidence"), str) and bool(x["evidence"].strip())

def validate_physical_feasibility(facts, beats, policy):
    """Require measured reach/path evidence; never infer geometry from prose."""
    out = []
    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        return [issue("physical.policy_schema", "physical_feasibility.schema_version", "Expected P3 policy schema version 1")]
    idx, errors = validate_fact_registry(facts)
    if errors: return [issue("physical.fact_registry_invalid", "canonical_facts", "P3 requires a valid canonical fact registry")]
    entities, locations, anchors, frames = (idx[k] for k in ("entities", "locations", "anchors", "frames"))
    need_reach = policy.get("require_reachability", True) is True
    need_path = policy.get("require_tool_path", True) is True
    need_timing = policy.get("require_timing", False) is True
    shot_beats, budgets = {}, {}
    for i, row in enumerate(rows(policy.get("shot_budgets"))):
        p = f"physical_feasibility.shot_budgets[{i}]"
        if not isinstance(row, dict) or not isinstance(row.get("shot_id"), str) or not row["shot_id"].strip():
            out.append(issue("physical.shot_budget_shape", p, "Shot budget requires shot_id")); continue
        sid = row["shot_id"]
        if sid in budgets:
            out.append(issue("physical.shot_budget_duplicate", p, "Shot budget must be unique per shot")); continue
        if not positive(row.get("max_duration_ms")):
            out.append(issue("physical.shot_budget_value", p, "max_duration_ms must be positive")); continue
        prov = row.get("provenance")
        if not isinstance(prov, dict) or prov.get("source") not in SOURCES - {"measured"}:
            out.append(issue("physical.shot_budget_provenance", p, "Shot budget needs approved brief/story provenance")); continue
        budgets[sid] = row

    for bi, beat in enumerate(rows(beats)):
        if not isinstance(beat, dict): continue
        bp = f"world_state.beats[{bi}]"
        sid = beat.get("shot_id")
        if isinstance(sid, str) and sid: shot_beats.setdefault(sid, []).append(beat)
        ops = rows(beat.get("operations"))
        uses = [(oi, op) for oi, op in enumerate(ops) if isinstance(op, dict) and op.get("type") == "use"]
        phys = beat.get("physical") or {}
        if not isinstance(phys, dict):
            out.append(issue("physical.beat_shape", bp + ".physical", "Physical evidence must be an object")); phys = {}

        # Touch, support and grip are distinct. Only grip changes hand occupancy.
        for ci, c in enumerate(rows(phys.get("contacts"))):
            cp = f"{bp}.physical.contacts[{ci}]"
            if not isinstance(c, dict):
                out.append(issue("physical.contact_shape", cp, "Contact must be an object")); continue
            actor, hand, ent, rel = c.get("actor_id"), c.get("hand"), c.get("entity_id"), c.get("relation")
            if actor not in entities or entities.get(actor, {}).get("kind") != "character" or hand not in ("left", "right"):
                out.append(issue("physical.contact_actor_hand", cp, "Contact needs a registered actor and hand")); continue
            if ent not in entities or entities.get(ent, {}).get("kind") not in ("prop", "tool", "object"):
                out.append(issue("physical.contact_entity", cp, "Contact target must be a registered physical object")); continue
            if rel not in RELATIONS:
                out.append(issue("physical.contact_relation", cp, "Relation must be touch, support or grip")); continue
            if not evidence(c): out.append(issue("physical.contact_evidence", cp, "Contact needs visible evidence"))
            snaps = [beat.get("state_before"), beat.get("state_after")]
            held = [isinstance(s, dict) and s.get("actors", {}).get(actor, {}).get("hands", {}).get(hand) == ent for s in snaps]
            if rel == "grip" and not any(held):
                out.append(issue("physical.grip_contact_mismatch", cp, "Grip contact must match canonical hand occupancy"))
            if rel == "support":
                surface = c.get("support_surface_id")
                if surface not in locations:
                    out.append(issue("physical.support_surface", cp, "Support needs a registered surface/location"))
                elif not any(isinstance(s, dict) and s.get("objects", {}).get(ent, {}).get("location_id") == surface for s in snaps):
                    out.append(issue("physical.support_state_mismatch", cp, "Object must be located on the declared support surface"))
                if any(held): out.append(issue("physical.support_not_grip", cp, "Support-only contact cannot also claim the same hand grips the object"))

        reach_rows, path_rows = rows(phys.get("reach_checks")), rows(phys.get("tool_paths"))
        timing = phys.get("timing")
        for oi, op in uses:
            opath = f"{bp}.operations[{oi}]"
            actor, hand, target = op.get("actor_id"), op.get("hand"), op.get("target_anchor_id")
            if need_reach:
                found = [x for x in reach_rows if isinstance(x, dict) and x.get("operation_index") == oi]
                if len(found) != 1:
                    out.append(issue("physical.reach_check_missing", opath, "Each tool use needs exactly one reach check", 1, len(found)))
                else:
                    r = found[0]; rp = f"{bp}.physical.reach_checks[{reach_rows.index(r)}]"
                    if any(r.get(k) != v for k, v in (("actor_id", actor), ("hand", hand), ("target_anchor_id", target))):
                        out.append(issue("physical.reach_check_mismatch", rp, "Reach check does not match action actor/hand/target"))
                    if r.get("status") == "unreachable":
                        out.append(issue("physical.target_unreachable", rp, "Target is outside the declared reach envelope"))
                    elif r.get("status") != "reachable":
                        out.append(issue("physical.reachability_unknown", rp, "Reachability is unknown; no pass inferred"))
                    else:
                        frame = r.get("coordinate_frame_id")
                        if r.get("basis") != "measured" or frame not in frames or not positive(r.get("max_reach_mm")) or not nonnegative(r.get("target_distance_mm")):
                            out.append(issue("physical.reach_measurement_missing", rp, "Reach pass needs measured distance/limit in a registered frame"))
                        elif r["target_distance_mm"] > r["max_reach_mm"]:
                            out.append(issue("physical.reach_limit_exceeded", rp, "Target distance exceeds measured reach limit", r["max_reach_mm"], r["target_distance_mm"]))
                        if not isinstance(r.get("evidence"), str) or not r["evidence"].strip():
                            out.append(issue("physical.reach_evidence", rp, "Measured reach check needs evidence"))
            if need_path:
                found = [x for x in path_rows if isinstance(x, dict) and x.get("operation_index") == oi]
                if len(found) != 1:
                    out.append(issue("physical.tool_path_missing", opath, "Each tool use needs exactly one path check", 1, len(found)))
                else:
                    p = found[0]; pp = f"{bp}.physical.tool_paths[{path_rows.index(p)}]"
                    if any(p.get(k) != v for k, v in (("tool_id", op.get("tool_id")), ("actor_id", actor), ("hand", hand), ("target_anchor_id", target))):
                        out.append(issue("physical.tool_path_mismatch", pp, "Path does not match action tool/actor/hand/target"))
                    nodes = p.get("nodes")
                    if not isinstance(nodes, list) or len(nodes) < 2 or any(n not in locations and n not in anchors for n in nodes) or nodes[-1] != target:
                        out.append(issue("physical.tool_path_nodes", pp, "Path needs registered nodes and must end at the canonical target anchor"))
                    elif isinstance(beat.get("state_before"), dict):
                        actor_location = beat["state_before"].get("actors", {}).get(actor, {}).get("location_id")
                        if actor_location is not None and nodes[0] != actor_location:
                            out.append(issue("physical.tool_path_origin_mismatch", pp, "Tool path must start from the actor's known scene location", actor_location, nodes[0]))
                    if p.get("clearance_status") == "blocked":
                        out.append(issue("physical.tool_path_blocked", pp, "Tool path is blocked"))
                    elif p.get("clearance_status") != "clear":
                        out.append(issue("physical.tool_path_clearance_unknown", pp, "Tool path clearance is unknown; no pass inferred"))
                    else:
                        frame = p.get("coordinate_frame_id")
                        if p.get("basis") != "measured" or frame not in frames or not nonnegative(p.get("minimum_clearance_mm")) or not nonnegative(p.get("required_clearance_mm")):
                            out.append(issue("physical.tool_path_measurement_missing", pp, "Clear path needs measured clearances in a registered frame"))
                        elif p["minimum_clearance_mm"] < p["required_clearance_mm"]:
                            out.append(issue("physical.tool_path_clearance_insufficient", pp, "Measured path clearance is below requirement", p["required_clearance_mm"], p["minimum_clearance_mm"]))
                        if not isinstance(p.get("evidence"), str) or not p["evidence"].strip():
                            out.append(issue("physical.tool_path_evidence", pp, "Measured path check needs evidence"))
            minimum = op.get("minimum_duration_ms")
            if minimum is not None and not positive(minimum):
                out.append(issue("physical.operation_min_duration", opath, "Operation minimum duration must be positive"))

        if need_timing and ops and not isinstance(timing, dict):
            out.append(issue("physical.timing_missing", bp + ".physical.timing", "Policy requires timing evidence for every physical beat"))
        if timing is not None:
            tp = bp + ".physical.timing"
            if not isinstance(timing, dict) or not positive(timing.get("duration_ms")):
                out.append(issue("physical.timing_shape", tp, "Timing needs positive duration_ms"))
            else:
                prov = timing.get("provenance")
                if not isinstance(prov, dict) or prov.get("source") not in SOURCES:
                    out.append(issue("physical.timing_provenance", tp, "Timing needs approved or measured provenance"))
                minimum = timing.get("minimum_duration_ms")
                if minimum is not None and not positive(minimum):
                    out.append(issue("physical.timing_minimum", tp, "minimum_duration_ms must be positive"))
                elif minimum is not None and timing["duration_ms"] < minimum:
                    out.append(issue("physical.timing_infeasible", tp, "Beat duration is below declared minimum", minimum, timing["duration_ms"]))
                op_min = sum(x.get("minimum_duration_ms", 0) for x in ops if isinstance(x, dict) and positive(x.get("minimum_duration_ms")))
                if op_min and timing["duration_ms"] < op_min:
                    out.append(issue("physical.operation_time_budget", tp, "Beat duration cannot fit declared operation minimums", op_min, timing["duration_ms"]))

    for sid, budget in budgets.items():
        group = shot_beats.get(sid, [])
        durations = [b.get("physical", {}).get("timing", {}).get("duration_ms") if isinstance(b.get("physical"), dict) and isinstance(b.get("physical", {}).get("timing"), dict) else None for b in group]
        if not group or any(not positive(x) for x in durations):
            out.append(issue("physical.shot_timing_incomplete", f"shots.{sid}", "Every beat in a budgeted shot needs a positive duration")); continue
        total = sum(durations)
        if total > budget["max_duration_ms"]:
            out.append(issue("physical.shot_budget_exceeded", f"shots.{sid}", "Summed duration exceeds shot budget", budget["max_duration_ms"], total))
    return out
