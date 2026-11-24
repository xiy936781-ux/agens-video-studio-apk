# P7 — Unified Director IR and Constraint-Driven Compilation

Version: `7.0.0`  
Status: production code-path integration; isolated test suite and offline replay verified.

## Design objective

P7 replaces repeated field-by-field repair with one canonical action-event graph. Story bible, cast, screenplay, scene bible, entity registry and world-state ledger remain sourced from the existing Video Studio project model and are carried through the IR adapter. For action timing and camera semantics, P7 has explicit authoritative fields and deterministic projections.

## Source-of-truth rules

- `action_beats` is the canonical event list. It may contain 1–48 atomic actions per shot; there is no fixed three-beat rule.
- Each action event has a stable `beat_id`, explicit `start_seconds` / `end_seconds`, `subject`, `action`, `object`, `visible_result`, `world_state_delta`, and its own `participant_ids`.
- `hand_tool_state.participants` keys must match that event's actual `participant_ids`. Participant sets may vary from event to event.
- For the same actor appearing in adjacent events, `left_hand`, `right_hand`, and `tools` state must carry exactly from the previous `after` to the next `before`. The same invariant applies at shot boundaries for actors shared by adjacent shots.
- `presence_events` explicitly represent real visible entry/exit actions. A change in action participants alone does not imply a character entered or left the scene.
- `camera_move_type` is the structured authority. Camera-movement prose must agree with the enum. Negated statements such as “no pull-out” are not interpreted as positive camera motion; character movement is not interpreted as camera movement.
- Scene and zone identities, structured world-state snapshots and a route/continuity note for every shot after the first are required for delivery validation.
- `action_steps` and `beat_schedule` are compiler-owned compatibility projections. Models and repair patches cannot author them. They are regenerated from `action_beats`.

## Pipeline

`adapt_legacy_plan` reads the current project format without mutating it. `validate_ir` checks identities, variable-length atomic events, exact timeline coverage, per-event actors and hand/tool states, cross-shot continuity, spatial contracts and camera semantics. `compile_ir` writes the compatibility plan from the IR; the source plan is never mutated. `run_p7` performs normalize → validate → compile → validate and reports source fingerprints and side-effect counters.

`ConvergenceController` supports at most three configured rounds and stops on repeated issue fingerprints or no progress. The active AI Director uses a stricter persisted ceiling of two complete repair/review rounds and at most two correction attempts for each scoped repair. Repeated issue fingerprints stop the loop; unresolved findings remain blocked for review rather than generating endless patches.

## Entry points

- `director_ai2_candidate/ai_director_team.py`: active production AI Director; imports P7 IR validation and shared P7 role policies.
- `storyboard_director.py`: keeps variable-length action lists and does not invent timestamps.
- `director_preflight.py`: uses P7 positive-camera semantics and delivery validator for structured action events.
- `video_architecture/director/`: modular offline implementation shares the same P7 role policy, validator and projections.

## Verification

The P7 suite covers variable action counts, changing actor participation, hand/tool continuity, cross-shot state carry, timeline gaps/overlaps, missing timestamps, camera negation, enum/text mismatch, compiler idempotence and bounded convergence. Historical failed AI-director task plans are replayed in-memory with no task writes, no provider calls and no video calls.

A P7 `ready_for_independent_review` result means deterministic structural constraints pass; it does **not** mean the five independent AI reviewers passed or authorize video generation.

Exact duplicate entity registry rows emitted by per-shot continuity agents are collapsed to one canonical record. Two records with the same stable ID but conflicting definitions are a blocking integrity error.
