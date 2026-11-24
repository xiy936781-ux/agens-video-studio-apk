"""Pure state-machine candidate for per-segment QA gating; not wired into production."""
BLOCKING = {"review", "uncertain", "fail", "error"}
PASS_STATES = {"pass", "human_approved", "auto_pass_with_warnings"}


def _segment(parent, index):
    return next((x for x in parent.get("segments", [])
                 if isinstance(x, dict) and int(x.get("index", -1)) == int(index)), None)


def segment_gate(parent, segment_index):
    """Whether the scheduler may submit this segment without bypassing prior QA."""
    if not parent.get("director_quality_enabled") or int(parent.get("director_quality_mode") or 0) < 2:
        return "allow"
    index = int(segment_index)
    if index <= 0:
        return "allow"
    previous = _segment(parent, index - 1)
    if not previous or previous.get("status") != "succeeded":
        return "wait_for_previous_segment"
    record = ((parent.get("director_quality") or {}).get("segments") or {}).get(str(index - 1)) or {}
    status = record.get("status")
    if status in PASS_STATES:
        return "allow"
    if status in BLOCKING:
        return "pause_quality_gate"
    return "wait_for_previous_quality"


def completed_segment_action(parent, segment_index):
    """Queue only the just-completed segment's QA; never auto-create or merge on uncertainty."""
    if not parent.get("director_quality_enabled") or int(parent.get("director_quality_mode") or 0) < 2:
        return "legacy_flow"
    segment = _segment(parent, segment_index)
    if not segment or segment.get("status") != "succeeded":
        return "wait"
    record = ((parent.get("director_quality") or {}).get("segments") or {}).get(str(segment_index)) or {}
    status = record.get("status")
    if status in PASS_STATES:
        segments = parent.get("segments", [])
        if segments and all(x.get("status") == "succeeded" for x in segments):
            if all((((parent.get("director_quality") or {}).get("segments") or {}).get(str(x.get("index")), {}) or {}).get("status") in PASS_STATES for x in segments):
                return "queue_merge"
        return "schedule_next_segment"
    if status in BLOCKING:
        return "pause_quality_gate"
    return "queue_quality_review"


def merge_gate(parent):
    """Strict all-segment pass or explicitly recorded human approval requirement."""
    if not parent.get("director_quality_enabled") or int(parent.get("director_quality_mode") or 0) < 2:
        return True
    segments = parent.get("segments", [])
    records = (parent.get("director_quality") or {}).get("segments") or {}
    if not segments or any(x.get("status") != "succeeded" for x in segments):
        return False
    return all((records.get(str(x.get("index"))) or {}).get("status") in PASS_STATES for x in segments)
