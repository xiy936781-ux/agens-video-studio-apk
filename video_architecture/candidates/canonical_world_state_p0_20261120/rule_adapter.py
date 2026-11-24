"""Opt-in shadow adapter for the existing modular RuleEngine."""
from __future__ import annotations
from canonical_world_state import validate_world_state, issue
from physical_feasibility import validate_physical_feasibility

NAMESPACE="ai_video_studio"
EXTENSION_KEY="canonical_world_state"
BLOCKING_MAPPING_CODES={
    "legacy.target_side_conflict", "legacy.target_side_lower_priority_conflict",
    "legacy.target_side_unresolved", "legacy.tool_holder_unresolved",
    "legacy.hand_state_unmapped", "legacy.zone_missing",
    "legacy.target_anchor_missing", "legacy.unregistered_object_reference",
}

def canonical_world_state_rule(project,cfg):
    """Validate the namespaced extension and block unresolved legacy mappings.

    Legacy projects without the extension remain untouched. Recoverable migration
    notes (empty old registries, known-prop recovery, byproducts) are diagnostics,
    not hard errors; uncertainty that changes physical meaning is a hard error.
    """
    extensions=project.get("extensions") if isinstance(project,dict) else None
    namespace=extensions.get(NAMESPACE) if isinstance(extensions,dict) else None
    payload=namespace.get(EXTENSION_KEY) if isinstance(namespace,dict) else None
    if payload is None:return []
    if not isinstance(payload,dict):return [issue("world.extension_shape",f"extensions.{NAMESPACE}.{EXTENSION_KEY}","Canonical world-state extension must be an object")]
    found=validate_world_state(payload.get("canonical_facts"),payload.get("beats"))
    physical_policy=payload.get("physical_feasibility")
    if physical_policy is not None:
        found.extend(validate_physical_feasibility(payload.get("canonical_facts"),payload.get("beats"),physical_policy))
    elif payload.get("require_physical_feasibility") is True:
        found.append(issue("physical.policy_missing", "extensions.ai_video_studio.canonical_world_state.physical_feasibility", "P3 was explicitly required but no P3 policy was supplied"))
    for row in payload.get("mapping_diagnostics") or []:
        if not isinstance(row,dict) or row.get("code") not in BLOCKING_MAPPING_CODES:continue
        code=row["code"]
        found.append(issue("world.legacy_mapping_blocker",f"legacy_mapping.{code}","Legacy field could not be mapped to a verified canonical physical fact",None,{k:v for k,v in row.items() if k!="detail"}))
    return found
