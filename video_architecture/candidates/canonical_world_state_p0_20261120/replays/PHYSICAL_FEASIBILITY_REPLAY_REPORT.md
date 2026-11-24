# P3 physical feasibility — historical read-only replay

- Mode: offline / read-only; provider, vision and video calls: 0.
- Policy requires measured reach checks and measured tool-path clearance for each `use` operation.
- The P3 replay does not repair the source tasks; it only reports missing or contradictory evidence.

## Task `972ea1d20ac74a768a22953fa123f9e7`
- Source hash unchanged: `True` (`cce5d939022c029ebc7d610393e2b6e37e7a5ca30834c4e984cdc942fa27838e`)
- Canonical beats: 9; tool-use operations: 0
- P3 issues: 0
- Issue codes: `{}`

## Task `3f29a353810c46379f00c9165c0e9f75`
- Source hash unchanged: `True` (`c2742376985277ca05cb407e4cb0f6ec0aa944f64bbce13223d1481fcc2ba5ff`)
- Canonical beats: 9; tool-use operations: 1
- P3 issues: 2
- Issue codes: `{"physical.reach_check_missing": 1, "physical.tool_path_missing": 1}`

## Interpretation

- Missing reach or tool-path data is deliberately reported as unknown/missing, never treated as a successful physical feasibility check.
- This pass validates the evidence contract, not real-world collision geometry. Metric reach and swept-volume clearance require a calibrated coordinate frame and measured inputs; the P3 validator does not synthesize those measurements.
