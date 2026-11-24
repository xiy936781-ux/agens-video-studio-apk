# P7 Root-Cause Repair Candidate 7.1.0-rca1

Isolated offline candidate; the live service does not import this package.

1. Camera negation is evaluated per cue, including coordinated lists such as “无摇移、推拉或变焦”; positive corrections after “但/而是/改为” remain detectable.
2. Hand/tool continuity stays fail-closed for real mismatches but normalizes typography and a very small explicit alias set (`扶住`/`托住`, `扶稳`/`托稳`, `扶着`/`托着`). It does not infer broad semantic equivalence.
3. IR v2 requires structured camera coverage: visible zones, visible actors, route-segment visibility, framing priority, and a geometry note. This is an evidence contract, not automated proof of physical feasibility; human review must still assess camera distance, field of view, occlusion and subject scale.

No model, provider, vision, video, external network, or production calls are part of this candidate.
