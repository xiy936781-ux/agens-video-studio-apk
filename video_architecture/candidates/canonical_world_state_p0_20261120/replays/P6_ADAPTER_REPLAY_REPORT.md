# P6 legacy adapter — read-only multi-task replay

- Mode: offline replay from three saved director plans using the isolated `legacy_adapter_p6.py` and `offline_pipeline_p6.py` modules.
- P3 policy: strict reach and tool-path evidence required for reconstructed tool-use operations.
- All source task files unchanged: **True**; all source plans unchanged: **True**.
- Provider/vision/video calls: **0**; video jobs created: **0**.

## Task `972ea1d20ac74a768a22953fa123f9e7` (historical state `failed`)
- Pipeline: **blocked**; P0/P1/P2/P3: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- Adapter diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.target_side_lower_priority_conflict": 1, "legacy.tool_holder_unresolved": 1}`.
- Pipeline issue codes: `["world.legacy_mapping_blocker", "world.required_action_missing"]`.
- Source task unchanged: **True**; source plan unchanged: **True**.
- P2: not requested; no shot-text patch was applied.

## Task `3f29a353810c46379f00c9165c0e9f75` (historical state `failed`)
- Pipeline: **blocked**; P0/P1/P2/P3: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`.
- Adapter diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.known_prop_recovered": 1, "legacy.non_entity_result_reference": 1, "legacy.target_side_unresolved": 1}`.
- Pipeline issue codes: `["physical.reach_check_missing", "physical.tool_path_missing", "world.legacy_mapping_blocker"]`.
- Source task unchanged: **True**; source plan unchanged: **True**.
- P2: not requested; no shot-text patch was applied.

## Task `f68b985052b646ee99edbd13c8d69251` (historical state `failed`)
- Pipeline: **pass**; P0/P1/P2/P3: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- Adapter diagnostics: `{}`.
- Pipeline issue codes: `[]`.
- Source task unchanged: **True**; source plan unchanged: **True**.
- P2: not requested; no shot-text patch was applied.

## Interpretation

The coffee-shop task previously had seven P1 mapping blockers. P6 now resolves the explicit scene-zone glass-door reference, matches character names/IDs instead of treating them as props, and does not demand a woodworking target anchor in a non-tool scene. It reaches P0 pass, P1 pass and overall pipeline pass with zero adapter diagnostics.
The two woodworking tasks remain blocked. P6 preserves the lower-priority target-side conflict and unresolved target-side diagnostics; the earlier task also remains blocked for unresolved tool holding/required action. With strict P3 enabled, the task containing a reconstructed tool-use operation still blocks for missing reach and tool-path evidence.
This report records a deterministic offline replay only. It does not change any historical five-review decision or imply that a plan is approved for video delivery. A subsequent, separately tested production integration now makes P6 selectable only as an advisory validator inside the P5 shadow observer; see `../P6_PRODUCTION_SHADOW_INTEGRATION.md`. This replay report itself was not produced by a production task.
