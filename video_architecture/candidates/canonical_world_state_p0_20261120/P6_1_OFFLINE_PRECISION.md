# P6.1 — isolated offline object-reference precision

P6.1 is a separate successor to the P6 adapter, implemented in separate modules so the original `legacy_adapter_p6.py` remains unchanged. Its validator is selectable only as a second advisory profile inside the existing P5 shadow observer, behind `ai_director_p6_1_shadow_enabled`.

## Files

- `legacy_adapter_p6_1.py`: conservative object-slot classification.
- `offline_pipeline_p6_1.py`: P6.1 replay wrapper that reuses the existing deterministic RuleEngine without changing shared rules.
- `tests/test_p6_1_adapter_enhancement.py`: positive and negative classification tests plus a production-isolation guard.
- `replays/P6_1_ADAPTER_REPLAY_REPORT.md`: four-task read-only replay.

## Classification policy

1. Explicit empty markers (`无`, `没有`, `none`, `null`, `不适用`, etc.) are treated as an empty object slot, not a prop. If the same action explicitly manipulates a physical object, P6.1 maps the unresolved target to the existing blocking unregistered-object rule.
2. A composite spatial phrase is treated as scene/location context only when the action also has traversal evidence (for example crossing or entering).
3. Known atmospheric/visual phenomena (warm light, steam, fog, rain drops, smoke, etc.) are non-prop references only when the action does not physically manipulate them.
4. Physical noun suffixes (device, fixture, generator, lamp, tool, container, cup, box, pipe, door, window, etc.) defeat the atmospheric exemption. Registered entities are resolved before contextual classification.
5. Unknown concrete objects remain blocking. Environmental words that are wiped, collected, moved, opened, handled or otherwise physically manipulated remain blocking unless registered.

## Safety boundary

- The production `legacy_adapter_p6.py`, `offline_pipeline_p6.py` and `rule_adapter.py` remain unchanged.
- `server.py` imports the P6.1 validator only inside the P5 worker when the independent `ai_director_p6_1_shadow_enabled` flag is true.
- P6.1 runs beside P6 for comparison; both are advisory-only and cannot affect five-review or delivery decisions. P5 remains the parent kill switch.
- Offline replay reads task snapshots only; no task/plan writes, provider calls, vision calls, video calls or job creation.
