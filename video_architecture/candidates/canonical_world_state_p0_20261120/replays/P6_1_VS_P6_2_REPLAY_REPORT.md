# P6.1 vs P6.2 — offline read-only five-task replay

- P6.1 and production modules were not changed.
- All source task files/plans unchanged: **True**.
- Provider, vision, video calls and new video jobs: **0**.

## `972ea1d20ac74a768a22953fa123f9e7`
- P6.1: **blocked**; P6.2: **blocked**.
- P6.1 stages: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 stages: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.target_side_lower_priority_conflict": 1, "legacy.tool_holder_unresolved": 1}`.
- Task/plan unchanged: **True / True**.

## `3f29a353810c46379f00c9165c0e9f75`
- P6.1: **blocked**; P6.2: **blocked**.
- P6.1 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`.
- P6.2 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`.
- P6.2 diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.known_prop_recovered": 1, "legacy.non_entity_result_reference": 1, "legacy.target_side_unresolved": 1}`.
- Task/plan unchanged: **True / True**.

## `f68b985052b646ee99edbd13c8d69251`
- P6.1: **pass**; P6.2: **pass**.
- P6.1 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 diagnostics: `{"legacy.character_reference_resolved": 4}`.
- Task/plan unchanged: **True / True**.

## `4018cfff7f324e4a8952e31aa4db1590`
- P6.1: **pass**; P6.2: **pass**.
- P6.1 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_object_reference": 1, "legacy.empty_world_state_ledger": 1, "legacy.environmental_reference": 2, "legacy.scene_context_reference": 1}`.
- Task/plan unchanged: **True / True**.

## `dee895fe2ecb4c85b07a58f2bca5127f`
- P6.1: **blocked**; P6.2: **pass**.
- P6.1 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "pass", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`.
- P6.2 diagnostics: `{"legacy.character_reference_resolved": 1, "legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1}`.
- Task/plan unchanged: **True / True**.

## Interpretation

P6.2 is a candidate-only deterministic mapping replay. Character suffix resolution requires participant-ID evidence and yields to explicit prop registration. String-form scene zones bind only to a unique plan zone ID; unresolved bindings block. Unknown concrete objects and the woodworking blockers are not exempted. This replay does not change any five-review decision or approve video delivery.
