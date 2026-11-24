# P4 unified offline pipeline — historical replay

- Mode: offline / read-only; no provider, vision or video calls.
- One entry point executed P0 facts/world-state, P1 mapping, the P2 transaction boundary (no patch submitted), and opt-in P3 physical evidence checks.
- P3 policy requires measured reachability and tool-path clearance for every reconstructed `use` operation.
- Source task files were not modified; no repair patch was applied.

## Task `972ea1d20ac74a768a22953fa123f9e7`
- Original state/stage: `failed` / `failed`
- Unified pipeline: **blocked**
- Stages: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`
- Stage issue counts: `{"P0_facts_and_world_state": 1, "P1_legacy_mapping": 2, "P2_atomic_repair": 0, "P3_physical_feasibility": 0}`
- Issue codes: `["world.legacy_mapping_blocker", "world.required_action_missing"]`
- Canonical reconstruction: `{"entities": 3, "characters": 1, "props": 2, "locations": 1, "anchors": 1, "constraints": 1, "beats": 9, "diagnostic_count": 4, "validation_issue_count": 1}`
- Source task unchanged: `True`; source plan unchanged: `True`
- Source task SHA-256: `cce5d939022c029ebc7d610393e2b6e37e7a5ca30834c4e984cdc942fa27838e`

## Task `3f29a353810c46379f00c9165c0e9f75`
- Original state/stage: `failed` / `failed`
- Unified pipeline: **blocked**
- Stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`
- Stage issue counts: `{"P0_facts_and_world_state": 0, "P1_legacy_mapping": 1, "P2_atomic_repair": 0, "P3_physical_feasibility": 2}`
- Issue codes: `["physical.reach_check_missing", "physical.tool_path_missing", "world.legacy_mapping_blocker"]`
- Canonical reconstruction: `{"entities": 3, "characters": 1, "props": 2, "locations": 1, "anchors": 1, "constraints": 1, "beats": 9, "diagnostic_count": 5, "validation_issue_count": 0}`
- Source task unchanged: `True`; source plan unchanged: `True`
- Source task SHA-256: `c2742376985277ca05cb407e4cb0f6ec0aa944f64bbce13223d1481fcc2ba5ff`

## Interpretation

- Task 972e remains blocked by required-action/world-state and legacy semantic mapping findings. The converter did not invent a `use` event, so P3 did not falsely claim geometry had been checked.
- Task 3f29 has a reconstructed tool-use event but no measured reach/path evidence; the unified pipeline blocks it at P3 in addition to any P0/P1 findings.
- P2 is available in the same pipeline entry point, but no patch was submitted for this historical replay. Its compare-and-set commit/rollback behavior is covered by synthetic end-to-end tests.
- A P3 pass is only as strong as its measured inputs. This pipeline does not create coordinates, anthropometry or collision geometry.
