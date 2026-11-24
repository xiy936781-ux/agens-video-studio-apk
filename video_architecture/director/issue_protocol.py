"""Stable-ID review and repair protocol with a legacy shot-number adapter."""
from __future__ import annotations
import copy, hashlib, re
from typing import Any
from .roles import REPAIR_FIELDS

PROTOCOL_VERSION = 1
SEVERITY_RANK = {"minor": 1, "major": 2, "critical": 3}

class IssueProtocolError(ValueError):
    """Review or repair data does not satisfy the canonical issue protocol."""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _shot_maps(legacy_plan: dict, canonical_project: dict | None = None):
    by_number = {}
    by_id = {}
    canonical_shots = {}
    if isinstance(canonical_project, dict):
        for seq in canonical_project.get("sequences") or []:
            for scene in (seq.get("scenes") or []) if isinstance(seq, dict) else []:
                for shot in (scene.get("shots") or []) if isinstance(scene, dict) else []:
                    if isinstance(shot, dict) and shot.get("id"):
                        canonical_shots[str(shot["id"])] = shot
    for index, shot in enumerate(legacy_plan.get("shots") or [], 1):
        if not isinstance(shot, dict):
            continue
        number = shot.get("shot_number", index)
        if isinstance(number, bool) or not isinstance(number, int):
            continue
        stable_id = str(shot.get("shot_id") or f"shot_{number:04d}")
        canonical = canonical_shots.get(stable_id)
        if canonical and canonical.get("id"):
            stable_id = str(canonical["id"])
        by_number[number] = stable_id
        by_id[stable_id] = number
    return by_number, by_id, canonical_shots


def _canonical_path(field_path: str, shot_number: int, stable_id: str,
                    canonical_project: dict | None = None) -> tuple[str, str]:
    path = str(field_path or "").strip()
    if path.startswith("plan."):
        path = path[5:]
    match = re.match(r"^shots\[(\d+)\](?:\.(.*))?$", path)
    if match:
        # The reviewer's full-plan shot index is provenance only; the explicit
        # shot number determines stable identity and takes precedence.
        suffix = match.group(2) or ""
    else:
        suffix = path
    suffix = suffix.strip(".")
    if not suffix or suffix in ("$shot", "shot"):
        return f"shot:{stable_id}", "$shot"
    # Array positions are not persistent identities. Treat the collection as
    # the reviewed field; element-level evidence remains in the issue text.
    # A nested indexed collection that has no canonical item IDs is scoped to
    # the stable parent field, avoiding mutable positional identifiers.
    array_root = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\[\d+\]", suffix)
    if array_root:
        suffix = array_root.group(1)
    else:
        suffix = re.sub(r"\[\d+\]", "", suffix)
    suffix = re.sub(r"\.+", ".", suffix).strip(".")
    return f"shot:{stable_id}.{suffix}", suffix


def canonicalize_reviews(reviews: list, legacy_plan: dict,
                         canonical_project: dict | None = None) -> list[dict]:
    """Normalize raw reviewer issues and group duplicate findings by stable path."""
    by_number, _, _ = _shot_maps(legacy_plan, canonical_project)
    grouped = {}
    for review in reviews or []:
        if not isinstance(review, dict):
            continue
        reviewer = str(review.get("reviewer") or "unknown_reviewer")
        for raw in review.get("issues") or []:
            if not isinstance(raw, dict):
                continue
            try:
                number = int(raw.get("shot") or raw.get("shot_number") or 1)
            except (TypeError, ValueError):
                number = 1
            stable_id = by_number.get(number)
            if stable_id is None:
                raise IssueProtocolError(f"review references unknown shot number:{number}")
            raw_path = str(raw.get("field_path") or "").strip()
            if not raw_path:
                raise IssueProtocolError("review issue is missing a field path")
            canonical_path, target_path = _canonical_path(
                raw_path, number, stable_id, canonical_project)
            if canonical_path.endswith(".") or canonical_path == f"shot:{stable_id}.":
                raise IssueProtocolError("review issue is missing a field path")
            severity = raw.get("severity") if raw.get("severity") in SEVERITY_RANK else "major"
            evidence = str(raw.get("evidence") or "")[:1000]
            diagnosis = str(raw.get("diagnosis") or "")[:800]
            request = str(raw.get("repair_request") or "")[:800]
            repairability = raw.get("repairability") if raw.get("repairability") in ("repairable", "not_repairable", "uncertain") else "uncertain"
            field_root = target_path.split(".", 1)[0] if target_path else ""
            if field_root not in REPAIR_FIELDS:
                repairability = "not_repairable"
            identity = "|".join((stable_id, canonical_path, diagnosis.strip().casefold()))
            key = _digest(identity)
            row = grouped.setdefault(key, {
                "protocol_version": PROTOCOL_VERSION,
                "issue_id": "ISSUE_" + key,
                "issue_type": "review_finding",
                "entity_ref": {"kind": "shot", "id": stable_id},
                "entity_id": stable_id,
                "field_path": canonical_path,
                "target_field_path": target_path,
                "severity": "minor",
                "reviewers": [], "evidence": [], "diagnoses": [],
                "repair_requests": [], "repairability": "repairable",
                "legacy_locator": {"shot_number": number,
                                   "field_path": str(raw.get("field_path") or "")},
            })
            if SEVERITY_RANK[severity] > SEVERITY_RANK[row["severity"]]:
                row["severity"] = severity
            if reviewer not in row["reviewers"]: row["reviewers"].append(reviewer)
            for value, target in ((evidence,"evidence"),(diagnosis,"diagnoses"),(request,"repair_requests")):
                if value and value not in row[target]: row[target].append(value)
            if repairability == "not_repairable": row["repairability"] = "not_repairable"
            elif repairability == "uncertain" and row["repairability"] != "not_repairable": row["repairability"] = "uncertain"
    result = list(grouped.values())
    result.sort(key=lambda x: (-SEVERITY_RANK[x["severity"]], x["entity_id"], x["field_path"], x["issue_id"]))
    return result


def build_repair_contract(issues: list[dict], scope_shot_number: int | None = None) -> dict:
    selected = []
    allowed_by_entity = {}
    for item in issues or []:
        if not isinstance(item, dict): continue
        locator = item.get("legacy_locator") or {}
        if scope_shot_number is not None and int(locator.get("shot_number") or 0) != int(scope_shot_number):
            continue
        if item.get("repairability") == "not_repairable":
            raise IssueProtocolError("repair_scope_contains_not_repairable_issue")
        selected.append({
            "issue_id": item["issue_id"],
            "entity_ref": copy.deepcopy(item["entity_ref"]),
            "field_path": item["field_path"],
            "severity": item["severity"],
            "reviewers": list(item.get("reviewers") or []),
            "evidence": list(item.get("evidence") or []),
            "diagnoses": list(item.get("diagnoses") or []),
            "requested_changes": list(item.get("repair_requests") or []),
            "repairability": item.get("repairability", "uncertain"),
            "legacy_locator": copy.deepcopy(item.get("legacy_locator") or {}),
        })
        entity_id = item["entity_ref"]["id"]
        allowed = allowed_by_entity.setdefault(entity_id, set())
        root = str(item.get("target_field_path") or "").split(".", 1)[0]
        allowed.add(root)
        if root == "action_steps":
            allowed.update({"action_steps", "action_beats", "state_contract", "world_state_before", "world_state_after"})
        if root in ("opening_state", "closing_state"):
            allowed.update({"state_contract", "world_state_before", "world_state_after"})
        if root in ("camera_move_type", "camera_movement"):
            allowed.update({"camera_move_type", "camera_movement"})
    if not selected:
        raise IssueProtocolError("repair_scope_has_no_canonical_issues")
    return {
        "protocol_version": PROTOCOL_VERSION,
        "patch_format": "legacy_shot_updates_v1",
        "identity_authority": "entity_ref.id",
        "issues": selected,
        "scope_entity_ids": sorted({x["entity_ref"]["id"] for x in selected}),
        "allowed_fields_by_entity": {key: sorted(value) for key, value in sorted(allowed_by_entity.items())},
        "policy": "Patch only the listed stable entities and allowed fields. shot_number is a compatibility locator only; do not use array indexes as issue identity. Every requested field must have a real before/after change or be explicitly marked unresolved.",
    }


def _read_stable_value(plan: dict, entity_id: str, field_path: str) -> tuple[bool, Any]:
    if field_path.startswith("shot:"):
        prefix, _, suffix = field_path.partition(".")
        if prefix[5:] != entity_id:
            return False, None
        row = next((x for i, x in enumerate(plan.get("shots") or [], 1)
                    if isinstance(x, dict) and str(x.get("shot_id") or f"shot_{int(x.get('shot_number', i)):04d}") == entity_id), None)
        if row is None: return False, None
        path = suffix
    elif field_path.startswith("beat:"):
        prefix, _, suffix = field_path.partition(".")
        beat_id = prefix[5:]
        row = None
        for shot in plan.get("shots") or []:
            if not isinstance(shot, dict): continue
            for beat in shot.get("action_beats") or []:
                if isinstance(beat, dict):
                    candidate = beat.get("beat_id") or beat.get("id")
                    # Legacy beat records do not necessarily carry canonical IDs.
                    if candidate and str(candidate) == beat_id:
                        row = beat; break
            if row is not None: break
        if row is None:
            return False, None
        path = suffix
    else:
        return False, None
    if not path:
        return True, copy.deepcopy(row)
    value = row
    for token in path.split("."):
        if not token: return False, None
        if not isinstance(value, dict) or token not in value:
            return False, None
        value = value[token]
    return True, copy.deepcopy(value)


def verify_repair_coverage(before_plan: dict, after_plan: dict,
                           repair_contract: dict) -> dict:
    unresolved = []; checked = 0; comparisons = []
    for issue in repair_contract.get("issues") or []:
        entity = issue.get("entity_ref") or {}
        entity_id = str(entity.get("id") or "")
        path = str(issue.get("field_path") or "")
        old_exists, old = _read_stable_value(before_plan, entity_id, path)
        new_exists, new = _read_stable_value(after_plan, entity_id, path)
        changed = old_exists != new_exists or (old_exists and new_exists and old != new)
        comparison = {"issue_id": issue.get("issue_id"), "entity_id": entity_id,
                      "field_path": path, "before_exists": old_exists,
                      "after_exists": new_exists, "changed": changed}
        comparisons.append(comparison); checked += 1
        if not changed:
            unresolved.append({**comparison, "reason": "Stable issue target did not change or could not be resolved."})
    return {"protocol_version": PROTOCOL_VERSION, "checked_issue_count": checked,
            "changed_issue_count": checked - len(unresolved),
            "unresolved": unresolved, "comparisons": comparisons,
            "all_issues_covered": bool(checked) and not unresolved}


def validate_patch_scope(repair_contract: dict, patch_rows: list[dict]) -> None:
    expected = {int(x["legacy_locator"]["shot_number"]): x["entity_ref"]["id"]
                for x in repair_contract.get("issues") or []}
    allowed = repair_contract.get("allowed_fields_by_entity") or {}
    if not isinstance(patch_rows, list) or not patch_rows:
        raise IssueProtocolError("patch_has_no_shot_updates")
    seen = set()
    for row in patch_rows:
        if not isinstance(row, dict) or not isinstance(row.get("updates"), dict):
            raise IssueProtocolError("patch_row_is_invalid")
        try: number = int(row.get("shot_number"))
        except (TypeError, ValueError): raise IssueProtocolError("patch_row_has_invalid_shot_number") from None
        if number not in expected:
            raise IssueProtocolError("patch_contains_entities_outside_authorized_scope")
        seen.add(number)
        entity_id = expected[number]
        # Compiler-owned projections may never be patched by a model.
        # Reject explicitly rather than silently ignoring a second source of truth.
        derived_fields = set(row["updates"]) & {"action_steps", "beat_schedule"}
        if derived_fields:
            raise IssueProtocolError("patch_contains_fields_outside_authorized_scope")
        # Unknown/non-repairable fields remain discarded by the legacy adapter.
        fields = set(row["updates"]) & set(REPAIR_FIELDS)
        permitted = set(allowed.get(entity_id) or [])
        if fields - permitted:
            raise IssueProtocolError("patch_contains_fields_outside_authorized_scope")
    if not seen:
        raise IssueProtocolError("patch_has_no_authorized_entity_updates")
