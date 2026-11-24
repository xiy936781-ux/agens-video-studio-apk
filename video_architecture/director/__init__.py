"""Modular AI Director with a legacy-compatible module-level facade.

Production still uses the original implementation. This facade exposes the
same named workflow helpers so the original test suite can be replayed against
the isolated modular implementation.
"""
from .errors import AIDirectorError, RepairCoverageError
from .roles import (ENDPOINT, TEXT_MODEL, ROLE_ORDER, REVIEWERS, SHOT_FIELDS,
                    REPAIR_FIELDS, STATUSES, SEVERITIES, CAMERA_MOVE_TYPES,
                    ROLE_OUTPUTS, ROLE_PROMPTS, _install_linked_hand_state_examples)
from .provider import _json_from_response, _call_role
from .normalization import (_fingerprint, _apply_role_shots,
    _normalize_shot_role_result, _sync_beat_schedule, _normalize_initial_plan)
from .validation import (_action_state_mismatches, _cross_shot_state_mismatches,
    _state_text_without_punctuation, _align_punctuation_only_cross_shot_state_edges,
    _has_positive_camera_motion, _validate_cross_shot_contracts,
    _validate_camera_motion_semantics, _delivery_structural_blockers,
    _is_finite_second, _validate_action_state, _validate_story_bible_timeline,
    _validate_screenwriter_timeline, _build_story_beat_catalog,
    _validate_story_beat_coverage)
from .planning import (_run_shot_role, _run_continuity_supervisor_per_shot,
    _run_action_director_per_shot, _draft_story_bible_with_correction,
    _draft_screenplay_with_correction, _draft_storyboard_with_correction)
from .reviews import (_normalize_review, _run_reviewer, _group_issues, _review_vector)
from .repairs import (_preview_repair_candidate, _apply_repair, _merge_applied_fields,
    _format_applied_fields, _scope_repair_issues, _read_issue_path_value,
    _repair_issue_coverage, _complete_missing_state_snapshots_with_ai,
    _reconcile_repair_cross_shot_edges, _run_repair_with_correction)
from .orchestrator import run_ai_director
from .issue_protocol import (IssueProtocolError, canonicalize_reviews, build_repair_contract, verify_repair_coverage, validate_patch_scope)

__all__ = [name for name in globals() if not name.startswith("__")]
