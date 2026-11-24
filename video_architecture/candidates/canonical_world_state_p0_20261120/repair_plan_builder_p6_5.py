"""P6.5: create evidence-bound, non-executable repair plans for P6.4 findings."""
from __future__ import annotations
import copy, hashlib, json, re
from cross_shot_continuity_p6_4 import validate_cross_shot_continuity_p6_4

SCHEMA = "p6_5.repair_plan.v1"

def _canonical_hash(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def _shot_index(plan, number):
    for i, shot in enumerate(plan.get("shots") or []):
        if isinstance(shot, dict) and shot.get("shot_number") == number:
            return i
    return None

def _actor_id(issue, plan):
    actor = issue.get("participant_id")
    known = set()
    rows = plan.get("characters") or []
    story = plan.get("story_bible") if isinstance(plan.get("story_bible"), dict) else {}
    rows = rows or story.get("characters") or []
    for row in rows:
        if isinstance(row, dict) and row.get("id"):
            known.add(str(row["id"]))
    return str(actor) if actor is not None and str(actor) in known else None

def _paths_for(issue, plan):
    code = issue.get("code", "")
    shot_no = issue.get("shot")
    idx = _shot_index(plan, shot_no)
    if idx is None and code == "continuity.prop_holder_discontinuity_across_cut":
        idx = _shot_index(plan, shot_no)
    actor = _actor_id(issue, plan)
    if idx is None:
        return [], []
    base = f"shots[{idx}]"
    required, optional = [], []
    if code in ("continuity.cross_zone_move_not_visible", "continuity.opening_state_preempts_movement", "continuity.movement_after_interaction"):
        required = [f"{base}.action_beats", f"{base}.action_steps", f"{base}.beat_schedule", f"{base}.visual_prompt", f"{base}.opening_state", f"{base}.route_from_previous"]
        if actor:
            required.append(f"{base}.world_state_before.{actor}")
            required.extend([f"{base}.state_contract.character_start", f"{base}.state_contract.cut_in_anchor"])
        optional = [f"{base}.framing", f"{base}.camera_position", f"{base}.camera_movement", f"{base}.composition"]
    elif code in ("continuity.prop_pickup_without_visible_contact", "continuity.prop_handover_not_explicit", "continuity.prop_release_without_placement"):
        beat = issue.get("beat")
        if not isinstance(beat, int) or beat < 1:
            return [], []
        bi = beat - 1
        required = [f"{base}.action_beats[{bi}].action", f"{base}.action_beats[{bi}].visible_result", f"{base}.action_beats[{bi}].world_state_delta", f"{base}.action_steps", f"{base}.beat_schedule", f"{base}.visual_prompt"]
        optional = [f"{base}.action_beats[{bi}].hand_tool_state", f"{base}.world_state_before", f"{base}.world_state_after", f"{base}.state_contract"]
    elif code == "continuity.cross_shot_hand_state_conflict":
        required = [f"{base}.action_beats[0].hand_tool_state.participants.{actor}.{issue.get('part')}.before"] if actor and issue.get("part") in ("left_hand", "right_hand", "tools") else []
        optional = [f"shots[{max(0, idx-1)}].action_beats[-1].hand_tool_state.participants.{actor}.{issue.get('part')}.after"] if actor and issue.get("part") in ("left_hand", "right_hand", "tools") else []
    elif code == "continuity.prop_holder_discontinuity_across_cut":
        required = [f"{base}.action_beats[0].hand_tool_state"]
        optional = [f"shots[{max(0, idx-1)}].action_beats[-1].hand_tool_state"]
    return required, optional

def _guidance(code):
    data = {
      "continuity.cross_zone_move_not_visible": ("补齐角色跨区走位", "导演必须决定真实路径、可见动作和时间预算；在交接动作前加入含角色 ID、移动动词、起止区域及明确时间的可见节拍，并同步动作步骤、节拍表和视觉提示。当前开场/世界状态须仍位于起点，不能预先写成已到达吧台。", ["新增走位节拍必须处于任何端杯/接杯等身体交互之前", "节拍起止时间须在镜头时长内且不重叠", "opening_state 与 world_state_before 不得提前声明到达终点", "执行 P6.4 后 cross_zone_move_not_visible 与 opening_state_preempts_movement 均应消失"]),
      "continuity.opening_state_preempts_movement": ("修正开场状态抢先到达", "导演须确认人物实际从哪个区域开始；同步修正开场描述、路线、world_state_before 与 cut-in/character_start 契约，保留后续 timed movement 的真实到达过程。", ["开场位置与前镜头结束位置相容", "可见移动节拍先于目的地交互", "不能只改文字来绕过连续性检查"]),
      "continuity.movement_after_interaction": ("调整走位与交互先后", "导演须决定移动和实体交互的真实顺序；重排动作节拍及时间预算，使角色先完成可见到达，再接触咖啡杯或进行交接。", ["所有移动时间早于首个实体交互", "同步 action_beats、action_steps、beat_schedule 和 visual_prompt", "镜头总时长不变或经导演重新批准"]),
      "continuity.prop_pickup_without_visible_contact": ("补齐道具取用动作", "在指定节拍明确展示角色如何接触并取得道具（如从台面拿起）；同步动作、可见结果、世界状态变化、手部状态及视觉提示。不得凭空改变道具来源或手部归属。", ["必须出现可见接触/取得动作，而非只把 after 状态改成持有", "before/during/after 手部状态与道具持有人一致", "道具此前所在位置有证据支持"]),
      "continuity.prop_handover_not_explicit": ("补齐双人道具交接", "在指定节拍写明交出者、接收者、双方参与者 ID、接触和持有人变化；同步左右手状态与视觉提示。", ["交出者与接收者均在 participant_ids", "出现可见交接动作", "道具在同一时间点不能无解释地双重持有或无人持有"]),
      "continuity.prop_release_without_placement": ("补齐道具放置/释放", "导演须指定实际承托面或接收者，再补充放置动作、可见结果、道具位置变化及手部释放状态；不能猜测桌面/吧台等承托位置。", ["放置位置由原方案或导演明确指定", "释放后有明确支撑/接收状态", "手部状态与 world_state_after 一致"]),
      "continuity.cross_shot_hand_state_conflict": ("修复跨镜头手部状态冲突", "先核对上一镜头的 authoritative after 状态；若物理状态连续且证据明确，可将当前 before 精确对齐；若中间发生动作，必须增加可见转场动作而非直接覆盖状态。", ["不得抹掉真实发生的镜头间动作", "同一角色、同一只手和同一道具对齐", "变更有前镜头 after 或可见动作证据"]),
      "continuity.prop_holder_discontinuity_across_cut": ("修复跨镜头道具持有人断裂", "核对切口前后同一角色的同一只手；确认是连续持有、镜间交接还是角色离画。只有证据支持时调整当前 before，否则明确补充交接/放置过程。", ["不能把角色离画等同于放手", "不能无证据改变 holder", "切口两侧状态或中间交接有明确证据"])
    }
    return data.get(code, ("人工复核连续性问题", "请导演依据原始镜头证据确定修复方式；当前候选不提供自动修改内容。", ["保持原始事实，不得猜测"] ))

def build_repair_plans_p6_5(plan, continuity_result=None, *, task_id=None, source_file_sha256=None):
    """Build proposals only. No patch application or mutation is exposed."""
    source_snapshot = copy.deepcopy(plan)
    result = continuity_result or validate_cross_shot_continuity_p6_4(plan)
    plan_hash = _canonical_hash(source_snapshot)
    items = []
    for issue in result.get("issues", []):
        code = issue.get("code", "unknown")
        required, optional = _paths_for(issue, source_snapshot)
        title, instruction, checks = _guidance(code)
        evidence = {k: copy.deepcopy(v) for k, v in issue.items() if k not in ("detail",)}
        rid = hashlib.sha256((code + "|" + plan_hash + "|" + json.dumps(evidence, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()[:20]
        items.append({"repair_id": "P65-" + rid, "issue_code": code, "title": title,
          "status": "awaiting_director_authored_content", "execution_mode": "proposal_only_no_auto_apply",
          "evidence": evidence, "source_plan_sha256": plan_hash,
          "field_scope": {"required_paths": required, "optional_paths": optional,
            "forbidden_roots": ["task", "input", "owner_sha256", "fingerprint", "ai_quality_gate", "ai_director_team", "ai_director_diagnostics", "legacy_rule_diagnostics"]},
          "authoring_instruction": instruction, "required_user_checks": checks,
          "preconditions": ["原始来源文件与方案哈希未变化", "导演确认问题对应的物理/叙事事实", "所修改字段全部位于 field_scope 白名单"],
          "postconditions": ["重新运行 P6.4 连续性检查", "重新运行 P0-P4 全链路候选验证", "五审仍须全部通过；本提案不签发视频凭据"],
          "rollback": {"triggers": ["来源哈希发生变化", "新增/加重任何阻断", "动作时间越界/重叠", "角色或道具状态与原始证据冲突", "任何修改超出字段白名单"],
            "method": "丢弃候选副本并恢复原始 plan 快照；不回写生产文件", "source_plan_sha256": plan_hash}})
    for proposal in result.get("proposals", []):
        path = proposal.get("path")
        if not isinstance(path, str) or not path.startswith("shots[") or not path.endswith(".before"):
            continue
        rid = hashlib.sha256(("exact-copy|" + plan_hash + "|" + path).encode()).hexdigest()[:20]
        items.append({"repair_id": "P65-" + rid, "issue_code": proposal.get("code"),
          "title": "语义等价状态的精确对齐建议", "status": "awaiting_director_approval",
          "execution_mode": "proposal_only_no_auto_apply", "source_plan_sha256": plan_hash,
          "evidence": {"path": path, "previous_after": proposal.get("authoritative_previous_after"), "current_before": proposal.get("current_before")},
          "field_scope": {"required_paths": [path], "optional_paths": [], "forbidden_roots": ["task", "input", "owner_sha256", "fingerprint"]},
          "change_preview": {"operation": "replace_exact_value", "path": path, "expected_current_value": proposal.get("current_before"), "proposed_value": proposal.get("authoritative_previous_after")},
          "preconditions": ["前镜头 after 是当前连续状态的权威来源", "目标字段现值仍与 expected_current_value 完全相同"],
          "postconditions": ["重新运行 P6.4 与 P0-P4 验证"],
          "rollback": {"triggers": ["任一前置条件不成立", "修改后验证出现新阻断"], "method": "撤销该精确字段变更并恢复来源 plan", "source_plan_sha256": plan_hash}})
    return {"schema": SCHEMA, "candidate": "P6.5", "task_id": task_id,
      "source": {"plan_sha256": plan_hash, "file_sha256": source_file_sha256},
      "status": "no_repair_needed" if not items else "manual_repair_plans_ready",
      "execution_mode": "proposal_only_no_auto_apply", "auto_apply": False,
      "issue_count": len(result.get("issues", [])), "proposal_count": len(items),
      "plans": items, "source_plan_mutated": plan != source_snapshot}

def _read_path(root, path):
    current = root
    for key, index in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[(-?\d+)\])?", path):
        if not isinstance(current, dict) or key not in current:
            raise KeyError(path)
        current = current[key]
        if index:
            if not isinstance(current, list): raise KeyError(path)
            current = current[int(index)]
    return current

def validate_repair_package_p6_5(package, source_plan, *, source_file_sha256=None):
    """Fail closed by recomputing scope from the source plan, never trusting proposal scope."""
    errors = []
    if not isinstance(package, dict) or package.get("schema") != SCHEMA:
        return {"status": "blocked", "errors": ["invalid_schema"]}
    current_hash = _canonical_hash(source_plan)
    source_diagnostics = validate_cross_shot_continuity_p6_4(source_plan)
    source = package.get("source") or {}
    if source.get("plan_sha256") != current_hash:
        errors.append("source_plan_hash_mismatch")
    if source.get("file_sha256") and source_file_sha256 is None:
        errors.append("source_file_hash_not_rechecked")
    elif source.get("file_sha256") and source.get("file_sha256") != source_file_sha256:
        errors.append("source_file_hash_mismatch")
    if package.get("auto_apply") is not False or package.get("execution_mode") != "proposal_only_no_auto_apply":
        errors.append("automatic_application_not_forbidden")
    for item in package.get("plans", []):
        if item.get("execution_mode") != "proposal_only_no_auto_apply":
            errors.append("plan_execution_mode_invalid")
        code = item.get("issue_code")
        evidence = item.get("evidence") or {}
        if code == "continuity.safe_exact_state_copy_candidate":
            verified = any(p.get("code") == code and p.get("path") == evidence.get("path") and p.get("authoritative_previous_after") == evidence.get("previous_after") and p.get("current_before") == evidence.get("current_before") for p in source_diagnostics.get("proposals", []))
            if not verified:
                errors.append("exact_copy_evidence_not_in_source_diagnostics")
            path = evidence.get("path")
            match = re.fullmatch(r"shots\[(\d+)\]\.action_beats\[0\]\.hand_tool_state\.participants\.([A-Za-z0-9_-]+)\.(left_hand|right_hand|tools)\.before", str(path or ""))
            if not match or int(match.group(1)) < 1:
                errors.append("exact_copy_path_invalid"); expected_required, expected_optional = [], []
            else:
                idx = int(match.group(1)); previous_path = path.replace(f"shots[{idx}].action_beats[0]", f"shots[{idx-1}].action_beats[-1]").replace(".before", ".after")
                expected_required, expected_optional = [path], []
                try:
                    actual_current = _read_path(source_plan, path)
                    actual_previous = _read_path(source_plan, previous_path)
                    if actual_current != evidence.get("current_before") or actual_previous != evidence.get("previous_after"):
                        errors.append("exact_copy_evidence_mismatch")
                except (KeyError, IndexError, TypeError):
                    errors.append("exact_copy_path_not_in_source")
            preview = item.get("change_preview") or {}
            if preview.get("operation") != "replace_exact_value" or preview.get("path") != evidence.get("path") or preview.get("expected_current_value") != evidence.get("current_before") or preview.get("proposed_value") != evidence.get("previous_after"):
                errors.append("exact_copy_preview_mismatch")
        else:
            verified = any({k: v for k, v in issue.items() if k != "detail"} == evidence for issue in source_diagnostics.get("issues", []) if issue.get("code") == code)
            if not verified:
                errors.append("issue_evidence_not_in_source_diagnostics")
            expected_required, expected_optional = _paths_for(evidence, source_plan)
            if "change_preview" in item:
                errors.append("unexpected_change_preview")
        scope = item.get("field_scope") or {}
        actual_required = scope.get("required_paths", [])
        actual_optional = scope.get("optional_paths", [])
        if set(actual_required) != set(expected_required) or len(actual_required) != len(set(actual_required)):
            errors.append("required_scope_does_not_match_policy")
        if set(actual_optional) != set(expected_optional) or len(actual_optional) != len(set(actual_optional)):
            errors.append("optional_scope_does_not_match_policy")
        if item.get("source_plan_sha256") != current_hash:
            errors.append("plan_source_hash_mismatch")
        if "patch" in item or "apply" in item or item.get("auto_apply") is True:
            errors.append("executable_patch_not_allowed")
    return {"status": "pass" if not errors else "blocked", "errors": errors, "plan_count": len(package.get("plans", [])), "source_plan_sha256": current_hash}
