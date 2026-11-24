# Historical failed-task replay — canonical world state

- Mode: offline / read-only
- Provider calls: 0; vision calls: 0; video calls: 0
- Source task files were read only and not modified.

## Task `972ea1d20ac74a768a22953fa123f9e7`
- Source snapshot SHA-256: `cce5d939022c029ebc7d610393e2b6e37e7a5ca30834c4e984cdc942fa27838e`
- Original state: `failed` / `failed`
- Shadow result: **blocked** (RuleEngine: `blocked`, issues=3)
- Legacy: 3 shots, 9 action beats, entity_registry=0, world_state_ledger=0
- Canonical reconstruction: 3 entities (1 characters, 2 props), 1 locations, 1 anchors, 9 beats
- Diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.target_side_lower_priority_conflict": 1, "legacy.tool_holder_unresolved": 1}`
- Deterministic validation: `{"world.required_action_missing": 1}`
- Target anchors: `[{"id": "ANCHOR_PROP_BOARD_SHORT_EDGE_TARGET", "semantic_identity": "木板短边目标", "side_in_frame": "left"}]`
- Review cycle 1: revise, grouped issues=6, correction attempts=5
- Review cycle 2: revise, grouped issues=10, correction attempts=None

## Task `3f29a353810c46379f00c9165c0e9f75`
- Source snapshot SHA-256: `c2742376985277ca05cb407e4cb0f6ec0aa944f64bbce13223d1481fcc2ba5ff`
- Original state: `failed` / `failed`
- Shadow result: **blocked** (RuleEngine: `blocked`, issues=1)
- Legacy: 3 shots, 9 action beats, entity_registry=0, world_state_ledger=0
- Canonical reconstruction: 3 entities (1 characters, 2 props), 1 locations, 1 anchors, 9 beats
- Diagnostics: `{"legacy.empty_entity_registry": 1, "legacy.empty_world_state_ledger": 1, "legacy.known_prop_recovered": 1, "legacy.non_entity_result_reference": 1, "legacy.target_side_unresolved": 1}`
- Deterministic validation: `{}`
- Target anchors: `[{"id": "ANCHOR_PROP_BOARD_SHORT_EDGE_TARGET", "semantic_identity": "木板短边目标", "side_in_frame": "unresolved"}]`
- Review cycle 1: revise, grouped issues=14, correction attempts=3

## Interpretation

- Task 972e: Story Bible establishes the left short edge, while lower-priority shot text switches to the right short edge. The adapter keeps the higher-authority canonical side and reports the conflicting shot proposal. A sanding beat ends with an ambiguous right-hand/tool state, so it refuses to invent a verified use operation; the required-action invariant consequently blocks delivery.
- Task 3f29: The Story Bible is missing the sandpaper entity and provides no uniquely resolved short-edge side. The adapter recovers only the known `砂纸` tool reference from action beats, leaves the target side unresolved, and blocks delivery pending explicit resolution.
- The canonical converter is conservative: unresolved facts remain unresolved. The report does not claim these plans are repaired or ready.
