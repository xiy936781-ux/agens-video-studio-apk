# P6.1 adapter precision — offline four-task replay

- Mode: offline, read-only replay using the isolated `legacy_adapter_p6_1.py` and `offline_pipeline_p6_1.py` modules.
- Scope: two historical woodworking tasks, the earlier coffee-shop task, and the first real P6 production sample.
- P3 policy: strict reach and tool-path evidence required for reconstructed tool-use operations.
- All source task files unchanged: **True**; all source plans unchanged: **True**.
- Provider/vision/video calls: **0**; video jobs created: **0**.

## Task `972ea1d20ac74a768a22953fa123f9e7` (historical state `failed`)
- P6.1 pipeline: **blocked**.
- Stage statuses: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- Adapter diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.target_side_lower_priority_conflict": 1, "legacy.tool_holder_unresolved": 1}`.
- RuleEngine issue codes: `["world.legacy_mapping_blocker", "world.required_action_missing"]`.
- Source task and plan unchanged: **True / True**.
- P2 repair: not requested; no plan text was changed.

## Task `3f29a353810c46379f00c9165c0e9f75` (historical state `failed`)
- P6.1 pipeline: **blocked**.
- Stage statuses: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`.
- Adapter diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.known_prop_recovered": 1, "legacy.non_entity_result_reference": 1, "legacy.target_side_unresolved": 1}`.
- RuleEngine issue codes: `["physical.reach_check_missing", "physical.tool_path_missing", "world.legacy_mapping_blocker"]`.
- Source task and plan unchanged: **True / True**.
- P2 repair: not requested; no plan text was changed.

## Task `f68b985052b646ee99edbd13c8d69251` (historical state `failed`)
- P6.1 pipeline: **pass**.
- Stage statuses: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- Adapter diagnostics: `{}`.
- RuleEngine issue codes: `[]`.
- Source task and plan unchanged: **True / True**.
- P2 repair: not requested; no plan text was changed.

## Task `4018cfff7f324e4a8952e31aa4db1590` (historical state `failed`)
- P6.1 pipeline: **pass**.
- Stage statuses: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- Adapter diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_object_reference": 1, "legacy.empty_world_state_ledger": 1, "legacy.environmental_reference": 2, "legacy.scene_context_reference": 1}`.
- RuleEngine issue codes: `[]`.
- Source task and plan unchanged: **True / True**.
- P2 repair: not requested; no plan text was changed.

## Interpretation

The first real P6 production sample (`4018cfff7f324e4a8952e31aa4db1590`) reaches P0 pass and P1 pass under P6.1. Its former object-slot blockers are classified as one scene-context reference, two environmental references, and one explicit empty-object marker. These are non-blocking diagnostics; no physical entity is invented.
The earlier coffee-shop task (`f68b985052b646ee99edbd13c8d69251`) also remains pass. The two woodworking tasks remain blocked: the first retains P0 required-action and P1 target-side/tool-holder blockers; the second retains unresolved target-side mapping plus P3 reach and tool-path evidence blockers.
This report is a deterministic offline validation result only. It does not change historical task states or five-review decisions and does not approve any plan for video delivery. P6.1 is isolated from the production P5/P6 worker and is not enabled in production.
