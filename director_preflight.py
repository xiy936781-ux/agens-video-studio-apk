"""Deterministic, local-only preflight for AI-director storyboards.

No network, no image/video model, no task creation, and no quota consumption.
"""
import re

from video_architecture.p7.ir import adapt_legacy_plan as _p7_adapt_plan
from video_architecture.p7.validate import validate_ir as _p7_validate_ir, _positive_camera_mentions as _p7_positive_camera_mentions

VERSION = 2

# Deliberately conservative: count visible physical actions, not gaze or emotion.
_ACTIONS = (
    "深吸一口气", "转过身", "转身", "转回", "站起", "起身", "坐下", "蹲下",
    "抬起", "抬手", "放下", "挥手", "挥动", "伸手", "抓住", "拿起", "提起",
    "递给", "放置", "放在", "拾起", "捡起", "迈出", "迈步", "走出", "走向",
    "走进", "走到", "走开", "跨步", "调整", "整理", "拉开", "推开", "打开",
    "关闭", "轻触", "触碰", "触摸", "按下", "划动", "滑动", "翻开", "合上",
    "弯腰", "侧身", "下沉", "放松", "停下", "停住", "回头", "融入", "离开",
    "进入", "退出", "跳起", "伸展", "弯曲", "别到", "系上", "脱下", "摘下",
    "松开", "伸出", "缩回", "轻拍", "拍打", "换手", "换到", "挂上", "挂起",
    "迈开", "迈步", "迈出", "跨入", "跨进", "跨过", "踏入", "迈进", "行走", "行进", "走过",
    "向前走", "前行", "经过", "走动", "推门", "关上", "闭合", "垂下", "换到",
    "拉动", "摇动", "扭动", "压下", "压动", "推动", "拨动",
    "扶住", "扶起", "倚靠", "靠近", "挪动", "转头", "抬头", "低头", "俯身",
    "起步", "停步", "停靠", "弯下", "摆动", "晃动", "整理", "触发", "旋转",
)
_ACTION_RE = re.compile("|".join(re.escape(x) for x in sorted(_ACTIONS, key=len, reverse=True)))
_TIME_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:-|~|至|到)\s*(\d+(?:\.\d+)?)\s*秒")

_PROPS = {
    "包": ("手提包", "背包", "包"),
    "手机": ("手机", "电话"),
    "伞": ("雨伞", "雨伞", "伞"),
    "钥匙": ("钥匙",),
    "杯子": ("杯子", "水杯", "杯"),
    "书": ("书本", "一本书", "这本书", "手中的书"),
    "眼镜": ("眼镜",),
    "帽子": ("帽子", "帽"),
    "箱子": ("行李箱", "箱子", "箱"),
}
_DROP_WORDS = ("放下", "交给", "留在", "离开", "抛出", "丢弃", "收起", "放回", "脱下", "摘下")
_MOVEMENT_TRANSITION_WORDS = (
    "推开门", "推门", "开门", "走出", "走进", "走入", "走到", "走向", "跑出", "跑进", "跑向",
    "跨出", "跨入", "跨过门槛", "跨越门槛", "穿过", "穿门而过", "经过", "沿着", "登上", "爬上", "下楼", "上楼",
    "驶向", "驶入", "驶离", "移动到", "移动至", "移步", "步入", "离开", "抵达", "到达", "前往",
    "穿行", "绕过", "进入", "进入同一座", "穿过入口", "通过入口", "通过门", "穿过门", "乘车前往", "下车", "上车",
)
_ROUTE_MARKERS = (
    "经由", "穿过", "穿门而过", "经过", "沿着", "走廊", "门廊", "楼梯", "电梯",
    "通道", "桥", "门口", "门外", "大门", "院子", "街道",
)
_EDIT_TRANSITION_PREFIXES = (
    "硬切至", "硬切到", "直接切至", "直接切到", "匹配剪辑至", "匹配剪辑到",
    "叠化至", "叠化到", "溶解至", "溶解到", "交叉剪辑至", "交叉剪辑到",
)


def _find_props(text):
    text = str(text or "")
    return {key for key, aliases in _PROPS.items() if any(alias in text for alias in aliases)}


def _side_for(text, prop):
    text = str(text or "")
    aliases = _PROPS[prop]
    spans = []
    for alias in aliases:
        for match in re.finditer(re.escape(alias), text):
            spans.append((match.start(), match.end()))
    if not spans:
        return None
    sides = []
    for start, end in spans:
        left = text[max(0, start - 8):start]
        right = text[end:min(len(text), end + 8)]
        context = left + right
        has_left = "左" in context
        has_right = "右" in context
        if has_left and not has_right:
            sides.append("左")
        elif has_right and not has_left:
            sides.append("右")
    return sides[-1] if sides else None


def _issue(level, code, shot, message):
    return {"level": level, "code": code, "shot": shot, "message": message}


_LOCATION_FILLER_RE = re.compile(
    r"同一(?:座|栋|幢|间)?|开阔|宽敞|狭窄|宽阔|顶层|底层|一层|二层|三层|四层|五层|"
    r"第一层|第二层|第三层|楼上|楼下|前方|后方|附近|周围|区域|位置|一侧|另一侧"
)


def _location_core(value):
    """Normalize descriptive qualifiers while preserving meaningful place identity."""
    text = re.sub(r"[\s，。；：、,.!?！？（）()【】\[\]]+", "", str(value or ""))
    return _LOCATION_FILLER_RE.sub("", text)


def _has_explicit_location_transition(handoff, next_location):
    """Require a visible route and a recognizable destination (allowing harmless qualifiers)."""
    text = re.sub(r"\s+", "", str(handoff or ""))
    destination = re.sub(r"[\s，。；：、,.!?！？]+", "", str(next_location or ""))
    core = _location_core(destination)
    destination_named = bool(destination and destination in text)
    core_named = bool(core and len(core) >= 4 and core in _location_core(text))
    has_motion = any(word in text for word in _MOVEMENT_TRANSITION_WORDS)
    has_route = any(word in text for word in _ROUTE_MARKERS)
    has_explicit_edit = any(
        prefix in text and (destination_named or core_named) for prefix in _EDIT_TRANSITION_PREFIXES
    )
    return has_explicit_edit or (has_motion and (destination_named or core_named or has_route))


def _extract_shot_index(path):
    match = re.match(r"shots\[(\d+)\]", str(path or ""))
    return int(match.group(1)) + 1 if match else 0


def check_plan(plan):
    """Return ready/blocked status and actionable findings without external calls."""
    issues = []
    if not isinstance(plan, dict):
        return {"version": VERSION, "status": "blocked", "score": 0,
                "blocking_count": 1, "warning_count": 0,
                "issues": [_issue("block", "invalid_plan", 0, "导演方案结构无效")],
                "summary": "方案结构无效；未创建视频任务"}
    shots = plan.get("shots") if isinstance(plan.get("shots"), list) else []
    target = plan.get("target_seconds")
    expected = target // 10 if isinstance(target, int) and target in (30, 60) else 0
    if len(shots) != expected:
        issues.append(_issue("block", "shot_count", 0, "镜头数量与目标时长不匹配"))

    for idx, shot in enumerate(shots, 1):
        if not isinstance(shot, dict):
            issues.append(_issue("block", "invalid_shot", idx, "镜头结构无效"))
            continue
        actions = shot.get("action_steps") if isinstance(shot.get("action_steps"), list) else []
        if not actions or len(actions) > 48 or any(not str(x or "").strip() for x in actions):
            issues.append(_issue("block", "invalid_action_event_list", idx,
                                 "动作事件列表必须包含 1 至 48 个非空原子动作；数量由真实动作复杂度决定"))
        total_actions = 0
        ranges = []
        for beat_idx, beat in enumerate(actions, 1):
            beat = str(beat or "")
            count = len(_ACTION_RE.findall(beat))
            total_actions += count
            if count == 0:
                item = _issue("block", "no_visible_action", idx,
                              f"第 {beat_idx} 个动作节拍没有识别到明确的可见身体/道具动作；请写清可拍摄动作，不要只写情绪、凝视或静止状态")
                item["beat"] = beat_idx
                issues.append(item)
            if count > 4:
                item = _issue("block", "overloaded_beat", idx,
                              f"第 {beat_idx} 个动作节拍包含约 {count} 个身体/道具动作，10 秒内难以稳定完成；请拆分或删减")
                item["beat"] = beat_idx
                item["action_count"] = count
                issues.append(item)
            elif count == 4:
                item = _issue("warn", "dense_beat", idx,
                              f"第 {beat_idx} 个动作节拍较密集，建议保留一个主动作和一个自然过渡")
                item["beat"] = beat_idx
                item["action_count"] = count
                issues.append(item)
            matches = list(_TIME_RE.finditer(beat))
            if matches:
                ranges.append((float(matches[0].group(1)), float(matches[0].group(2)), beat_idx))
        if total_actions > 10:
            issues.append(_issue("warn", "high_action_load", idx,
                                 "整段动作量偏高；优先删减次要动作，避免模型漏做关键动作"))
        if ranges:
            if len(ranges) != len(actions):
                issues.append(_issue("block", "partial_timing", idx,
                                     "动作事件时间标注不完整；请为每个原子动作提供连续时间窗"))
            else:
                ranges.sort()
                valid = abs(ranges[0][0]) < 0.01 and abs(ranges[-1][1] - 10) < 0.01
                valid = valid and all(abs(ranges[i][1] - ranges[i + 1][0]) < 0.01 for i in range(len(ranges) - 1))
                valid = valid and all(b > a for a, b, _ in ranges)
                if not valid:
                    issues.append(_issue("block", "timing_gap_or_overlap", idx,
                                         "动作时间分配存在空档、重叠或未覆盖完整 10 秒"))

        camera = str(shot.get("camera_movement") or "")
        camera_terms = ("推进", "拉远", "横移", "摇镜", "俯拍", "仰拍", "跟拍", "环绕", "升降", "变焦", "手持")
        camera_count = len(_p7_positive_camera_mentions(camera))
        if camera_count > 2:
            issues.append(_issue("warn", "complex_camera", idx,
                                 "单段包含多种运镜要求；简化为一个主运镜，避免镜头执行不稳定"))
        camera_type = shot.get("camera_move_type")
        if camera_type == "static":
            positive = (_p7_positive_camera_mentions(camera) +
                        _p7_positive_camera_mentions(shot.get("visual_prompt"), prompt_context=True))
            if positive:
                issues.append(_issue("block", "camera_motion_conflict", idx,
                                     "结构化camera_move_type为static，但存在明确的正向摄影机运动指令：" + "、".join(sorted(set(positive)))))

    if any(isinstance(x, dict) and isinstance(x.get("action_beats"), list) and x.get("action_beats") for x in shots):
        try:
            p7_issues = _p7_validate_ir(_p7_adapt_plan(plan), require_camera=True)
            for finding in p7_issues:
                issues.append(_issue("block", finding.get("rule_id", "p7_validation"),
                                     _extract_shot_index(finding.get("field_path")),
                                     finding.get("message", "P7结构化约束未通过")))
        except Exception as exc:
            issues.append(_issue("block", "p7_validation_error", 0,
                                 "P7结构化验证异常：" + type(exc).__name__))

    # A cut must inherit key props and their explicit left/right placement.
    for idx in range(1, min(len(shots), expected)):
        prev = shots[idx - 1] if isinstance(shots[idx - 1], dict) else {}
        cur = shots[idx] if isinstance(shots[idx], dict) else {}
        closing = str(prev.get("closing_state") or "")
        opening = str(cur.get("opening_state") or "")
        handoff = str(prev.get("transition_to_next") or "")
        prev_props = _find_props(closing)
        next_props = _find_props(opening)
        for prop in sorted(prev_props):
            if prop not in next_props:
                if any(word in handoff for word in _DROP_WORDS):
                    continue
                issues.append(_issue("block", "prop_missing_at_cut", idx + 1,
                                     f"上一段结束状态中的关键道具“{prop}”没有出现在下一段开场状态；必须明确保留、交接或放下"))
                continue
            old_side = _side_for(closing, prop)
            new_side = _side_for(opening, prop)
            if old_side and new_side and old_side != new_side:
                issues.append(_issue("block", "prop_side_flip", idx + 1,
                                     f"关键道具“{prop}”从上一段的{old_side}侧变成下一段的{new_side}侧，存在瞬移/左右颠倒风险"))
        old_posture = "坐" if any(x in closing for x in ("坐姿", "坐在", "坐着")) else (
            "站" if any(x in closing for x in ("站姿", "站在", "站着", "站立")) else None)
        new_posture = "坐" if any(x in opening for x in ("坐姿", "坐在", "坐着")) else (
            "站" if any(x in opening for x in ("站姿", "站在", "站着", "站立")) else None)
        if old_posture and new_posture and old_posture != new_posture:
            issues.append(_issue("block", "posture_flip", idx + 1,
                                 "上一段结束姿态与下一段第 0 秒开场姿态冲突；应先补齐过渡动作"))

        old_location = str(prev.get("location") or "").strip()
        new_location = str(cur.get("location") or "").strip()
        if old_location and new_location and old_location != new_location:
            if not _has_explicit_location_transition(handoff, new_location):
                item = _issue("warn", "location_jump", idx + 1,
                              "相邻镜头地点发生变化，但上一段没有写明从原地点到新地点的具体移动路线，或明确剪辑到目标地点")
                item["from_shot"] = idx
                item["from_location"] = old_location
                item["to_location"] = new_location
                issues.append(item)

    blocking = sum(1 for x in issues if x["level"] == "block")
    warnings = sum(1 for x in issues if x["level"] == "warn")
    score = max(0, 100 - blocking * 25 - warnings * 5)
    # Any unresolved finding must be repaired before the plan becomes submit-ready.
    status = "blocked" if (blocking or warnings) else "ready"
    if blocking or warnings:
        summary = f"发现 {blocking} 项硬性问题、{warnings} 项待修订提醒；全部清除后才能提交"
    else:
        summary = "本地预检通过；未发现明显的时长、动作负荷或镜头连续性冲突"
    return {"version": VERSION, "status": status, "score": score,
            "blocking_count": blocking, "warning_count": warnings,
            "issues": issues[:40], "summary": summary,
            "quota_used": 0, "external_calls": 0}
