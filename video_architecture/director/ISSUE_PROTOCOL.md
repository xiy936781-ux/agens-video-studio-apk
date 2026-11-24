# P3 — Canonical review and scoped repair protocol

## Internal authority

`issue_protocol.py` is the canonical translation boundary for reviewer findings and repair authorization. Internal identity is a stable `entity_ref` (currently shot-level) plus a canonical field path such as `shot:shot_0002.visual_prompt`. Legacy `shot_number` and `shots[n].field` paths are retained only as compatibility metadata and are never used as the canonical issue identity.

Canonical review findings include:

- `protocol_version`, stable `issue_id`, and `issue_type`
- `entity_ref.kind/id` and stable `entity_id`
- stable `field_path` and human-readable `target_field_path`
- severity, contributing reviewers, evidence, diagnoses, and repair requests
- repairability state (`repairable`, `not_repairable`, or `uncertain`)
- `legacy_locator`, explicitly marked compatibility-only

Duplicate findings are consolidated by stable entity, stable field path, and diagnosis. Evidence and reviewer attribution are retained. Missing field paths, unknown shot references, and unsupported repair targets fail closed or become explicitly non-repairable.

## Repair authorization

`build_repair_contract()` derives the exact entity scope and allowed field roots. Known dependent fields are added only for explicit relationships: action-step changes may synchronize action beats and state snapshots; camera move type and movement are coupled; opening/closing state changes may synchronize continuity snapshots. Unknown legacy fields are ignored by the mutation adapter; registered repair fields outside the contract are rejected.

The current execution adapter still translates the stable entity back to `shot_number` for the legacy `shot_updates` response format. The stable `entity_ref.id` remains authoritative. This is a migration boundary, not the final provider payload format.

## Verified coverage

After `_apply_repair`, `verify_repair_coverage()` resolves every authorized stable field against the before/after plans. A repair is not accepted unless each requested target has a real value difference. The result records per-issue comparisons, changed count, and unresolved targets. The existing legacy field-path coverage check remains as a second compatibility guard. Coverage is saved in the repair checkpoint and review history.

## No-repair decisions

A finding marked `not_repairable` is preserved and stops automatic repair for that review cycle. It is not silently dropped or treated as passed. Uncertain findings remain visible and can be attempted, but must satisfy the same actual-change checks.

## Schemas and tests

- `contracts/review_issue.schema.json`
- `contracts/repair_contract.schema.json`
- `tests/test_review_issue_protocol.py`
- `tests/test_p3_orchestrator_protocol.py`

The full legacy 106-case suite is also run against the modular shadow package. Production continues to use the original Director until a separately approved cutover.
