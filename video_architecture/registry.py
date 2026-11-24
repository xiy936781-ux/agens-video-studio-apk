"""Read-only loaders for workflow profiles and observed model capabilities."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent
_REGISTRY = _ROOT / "registry"

class RegistryError(ValueError):
    """Invalid registry data or an unregistered capability/profile."""

def _load(name: str) -> dict[str, Any]:
    try:
        value = json.loads((_REGISTRY / name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistryError(f"cannot_load_registry:{name}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise RegistryError(f"invalid_registry_schema:{name}")
    return value

def _index(rows: Any, key: str, name: str) -> dict[str, dict[str, Any]]:
    if not isinstance(rows, list):
        raise RegistryError(f"invalid_registry_entries:{name}")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise RegistryError(f"invalid_registry_entry:{name}")
        identity = row.get(key)
        if not isinstance(identity, str) or not identity.strip() or identity in result:
            raise RegistryError(f"invalid_or_duplicate_id:{name}")
        result[identity] = row
    return result

def model_capabilities() -> dict[str, dict[str, Any]]:
    return _index(_load("model_capabilities.json").get("models"), "model_id", "models")

def workflow_profiles() -> dict[str, dict[str, Any]]:
    profiles = _index(_load("workflow_profiles.json").get("profiles"), "profile_id", "profiles")
    models = model_capabilities()
    from .rules import RuleEngine
    rule_sets = RuleEngine().rule_sets
    for profile in profiles.values():
        allowed = profile.get("allowed_model_ids")
        if not isinstance(allowed, list) or not allowed or any(x not in models for x in allowed):
            raise RegistryError("profile_has_invalid_model_references")
        if profile.get("rule_set_id") not in rule_sets:
            raise RegistryError("profile_references_unknown_rule_set")
    return profiles

def get_model_capability(model_id: str) -> dict[str, Any]:
    try:
        return model_capabilities()[str(model_id)]
    except KeyError:
        raise RegistryError("unknown_model") from None

def get_workflow_profile(profile_id: str) -> dict[str, Any]:
    try:
        return workflow_profiles()[str(profile_id)]
    except KeyError:
        raise RegistryError("unknown_workflow_profile") from None

def validate_submission(profile_id: str, model_id: str, target_seconds: int) -> dict[str, Any]:
    """Validate against a named workflow profile, not universal project rules."""
    profile = get_workflow_profile(profile_id)
    model = get_model_capability(model_id)
    if model_id not in profile["allowed_model_ids"]:
        raise RegistryError("model_not_supported_by_workflow")
    if isinstance(target_seconds, bool) or not isinstance(target_seconds, int):
        raise RegistryError("invalid_target_duration")
    if target_seconds not in profile.get("supported_target_durations_seconds", []):
        raise RegistryError("duration_not_supported_by_workflow")
    observations = model.get("workbench_observations", {}).get("long_video", {})
    if observations.get("available") is not True:
        raise RegistryError("long_video_not_supported_by_model")
    bounds = observations.get("segment_seconds_range")
    segment_seconds = profile.get("segment_duration_seconds")
    if (not isinstance(bounds, dict) or isinstance(segment_seconds, bool)
            or not isinstance(segment_seconds, (int, float))
            or not isinstance(bounds.get("minimum"), (int, float))
            or not isinstance(bounds.get("maximum"), (int, float))
            or not bounds["minimum"] <= segment_seconds <= bounds["maximum"]):
        raise RegistryError("profile_segment_outside_model_observed_range")
    return {"profile_id": profile_id, "rule_set_id": profile["rule_set_id"],
            "model_id": model_id, "target_seconds": target_seconds,
            "segment_seconds": segment_seconds}
