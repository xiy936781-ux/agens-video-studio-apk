# P5 fail-open shadow observer — historical replay

- Mode: offline / read-only replay of saved plans; not a live production shadow run.
- Production hook installed: **no**. Live production events observed: **0**.
- Observer is advisory only; it cannot mutate the plan or AI quality gate.
- No report sink or persistent write is performed by the observer.

## Task `972ea1d20ac74a768a22953fa123f9e7`
- Observer: `observed` / shadow result: `blocked`
- Stages: `{"P0_facts_and_world_state": "blocked", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "not_applicable_no_tool_use"}`
- Issue codes: `["world.legacy_mapping_blocker", "world.required_action_missing"]`
- Original plan unchanged: `True`; task file unchanged: `True`
- Delivery gate unchanged: `True`
- Effects: persistent writes=0, provider=0, vision=0, video=0
- Observer event ID: `1df84e58aa12d5083022d1b1701de6fa731a6e37d4c02e70226867a1c69ad648`

## Task `3f29a353810c46379f00c9165c0e9f75`
- Observer: `observed` / shadow result: `blocked`
- Stages: `{"P0_facts_and_world_state": "pass", "P1_legacy_mapping": "blocked", "P2_atomic_repair": "not_requested", "P3_physical_feasibility": "blocked"}`
- Issue codes: `["physical.reach_check_missing", "physical.tool_path_missing", "world.legacy_mapping_blocker"]`
- Original plan unchanged: `True`; task file unchanged: `True`
- Delivery gate unchanged: `True`
- Effects: persistent writes=0, provider=0, vision=0, video=0
- Observer event ID: `c289d3cf6c7e7f61dbe319e1622b01fbb937c2344b52a6382513debaf750f848`

## Interpretation

- The observer executes the P4 pipeline on a deep copy and returns only a compact advisory report. It does not touch saved task data or the gate.
- These are historical contract replays, not evidence that P5 has been installed in the live server. Live observation requires a separately approved server hook and a separate privacy/retention-controlled report sink.
