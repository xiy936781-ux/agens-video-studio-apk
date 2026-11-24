# P0/P1/P2 — canonical facts, legacy adaptation and atomic repair transactions

Status: **offline candidate only**. No production import, deployment, service restart or live provider call has occurred.

## P0 — canonical world state
- Immutable fact registry with stable character/prop/tool IDs, scene locations, coordinate frames, anchors, provenance and source priority.
- Physical edge identity is separate from camera-relative left/right labels; equal-authority conflicts stay unresolved.
- Per-beat before/after snapshots with two-hand object grips, explicit visible transitions, tool possession and teleport checks.

## P1 — legacy shadow adapter
- Converts Story Bible + legacy shot/action beats into canonical snapshots.
- Only explicit possession expressions are mapped; hover/preparation is not possession.
- Known omitted props can be recovered only by recognized entity names. Byproducts/descriptive phrases do not become new props.
- Unresolved target orientation/tool ownership becomes a blocking RuleEngine error.

## P2 — atomic repair transaction
- Strict `canonical_shadow_patch_v1` envelope and JSON Schema (`repair_patch.schema.json`).
- Every target includes a stable `shot_id` and a checked legacy shot-number locator. Each operation includes an expected-before SHA-256; stale patches are rejected.
- Allowlist: selected shot presentation fields, individual action-step text items, selected `state_contract` text fields, action-beat action/result/delta strings, and explicit left/right hand state strings.
- Protected: source brief, Story Bible, entity IDs/registries, canonical fact registry, object references, generated canonical snapshots, and arbitrary whole-shot/whole-beat replacement.
- Entire batch is preflighted before mutation. Duplicate/overlapping paths and malformed/extra keys are rejected.
- Dependency closure includes adjacent beats and previous/next shot cut endpoints. The implementation nevertheless regenerates and validates the complete canonical timeline, not just the touched subset.
- Changes are applied only to a private copy. The fact registry must remain identical; all requested semantic blocker codes must disappear; full canonical validation must pass. Otherwise result is `committed=false` with the original document returned unchanged.
- A transaction can clear its requested issues but still report `overall_shadow_status=blocked` if other blockers remain.

## Validation
- Candidate tests: **46 passed** across P0 invariants, legacy mapping, RuleEngine shadow integration and P2 transaction behavior.
- Existing architecture regression suites: **36 passed** (registry, rules, issue protocol, P2/P3 orchestration).
- JSON Schema, synthetic fixture and replay output JSON parse successfully. Runtime lacks the `jsonschema` package, so a third-party JSON Schema implementation was not available.
- Existing `test_director_modular_parity` remains a separately known mismatch in extracted legacy modules/role-output parity; these candidate files do not modify those modules.

## Historical transaction probes

Two existing failed AI Director task snapshots were read and probed with deliberately incomplete one-field patches:

1. `972ea1d20ac74a768a22953fa123f9e7`: transaction rejected with `target_semantic_issues_remain`; lower-priority conflicting shot text remained. A direct Story Bible patch attempt was rejected by the field allowlist.
2. `3f29a353810c46379f00c9165c0e9f75`: transaction rejected with `target_semantic_issues_remain`; the unresolved target side could not be invented through presentation text. A direct Story Bible patch attempt was rejected.

Both source snapshot SHA-256 values were identical before and after the probes. Detailed output: `replays/REPAIR_TRANSACTION_REPLAY_REPORT.md` and `replays/repair_transaction_replay_20261120.json`.

## Remaining limitations
- This transaction is a shadow/offline utility, not connected to the running AI Director repair loop.
- The legacy adapter still has only scene-zone locations, not precise tabletop coordinates/reachability. A natural-language patch is not considered proof of geometry; unresolved physical constraints remain blocking.
- P2 patches are restricted to textual and hand-state fields. A future action-graph-native patch format may be needed for richer physical edits, but must retain the same immutability and rollback rules.
- No provider/model, vision or video calls; no production or historical task writes; no services restarted. Production director SHA-256 remains `897d3e39aa43ef4067a2c7e84ca9c2e15d421068fe1e06f6c01a8c44c34d7c02`, and `data/jobs.json` remains `6e8b8110372aa7ae15ed3ad3ba5718ae881297f486fe96ee91d156e3198d5431`.


## P3 — evidence-gated physical feasibility (offline / opt-in shadow)

- Added `physical_feasibility.py`, `physical_feasibility.schema.json`, and `physical_evidence.schema.json`.
- Contact semantics are explicit: `touch`, `support`, and `grip` are not interchangeable. Grip must agree with the canonical hand ledger; support must agree with the registered surface and object location.
- Each `use` operation in a P3-enabled project requires exactly one reach check and one tool-path check. Both must match the operation's actor, hand, tool and target anchor. Positive claims require measured millimetre values, evidence and a registered coordinate frame; reach-limit and path-clearance bounds are enforced.
- A tool path must start at the actor's known scene location, use registered path nodes and terminate at the canonical target anchor. Unknown/blocked paths are blocking.
- Optional timing checks validate declared minimum operation/beat duration and sum beat durations against source-backed shot budgets.
- P3 is opt-in inside the existing shadow RuleEngine adapter. Projects without P3 configuration retain existing P0/P1/P2 behavior; an explicit P3 requirement without a policy is blocked.
- P3 candidate tests: **16 passed**. Full candidate suite after P3: **62 passed**. Existing architecture regression suites: **36 passed**.
- Historical replay was read-only. Task `3f29a353810c46379f00c9165c0e9f75` has one `use` operation and was blocked for missing reach and tool-path checks. Task `972ea1d20ac74a768a22953fa123f9e7` produced no `use` operation in the legacy conversion, so P3 did not claim geometric validation; it remains blocked by the earlier P0/P1 semantic and required-action findings. Both task-file hashes were unchanged.
- Limitation: P3 validates evidence and declared numeric bounds; it does not synthesize tabletop dimensions, anthropometry, obstacle shapes, collision geometry or reach measurements. A true metric collision solver needs calibrated geometry and measured actor/tool envelopes.
- No production integration, server restart, task/database write or provider/vision/video call.


## P4 — unified offline director validation workflow

- Added `offline_pipeline.py` as a single legacy-plan → canonical conversion → shared RuleEngine entry point.
- Unified report exposes P0 fact/world-state, P1 mapping, P2 atomic repair and P3 physical-feasibility stage statuses, issue counts, issue codes and canonical reconstruction summary.
- P2 can receive an optional compare-and-set patch. It uses the existing transaction module on an isolated copy; rejected or incomplete batches roll back and the original plan is validated. A committed batch is always reconverted and revalidated. The caller's plan remains unchanged.
- P3 remains opt-in. If a policy requires reach/path checks but no tool-use operations were reconstructed, the stage reports `not_applicable_no_tool_use` rather than a misleading `pass`.
- Unified historical replay: task 972e remains blocked at P0/P1; P3 is not applicable because no use operation could be reconstructed. Task 3f29 is blocked at P1 and P3; its one use operation lacks measured reach and tool-path evidence (two P3 issues). P2 was not invoked for these historical records.
- Both task source hashes were identical before/after replay. No task/database writes, production integration, server restart or provider/vision/video calls.
- P4-specific end-to-end tests: **10 passed**, including a complete P2 atomic patch commit, incomplete-patch rollback, P3 measured-evidence pass and P0/P1/P3 blocking paths.


## P5 — fail-open shadow observer integration contract

- Read-only inspection verified the production seam: `server.py::_process_ai_director_task()` immediately after `ai_director_team.run_ai_director(...)` returns and before reading `ai_quality_gate`. The imported production director is `director_ai2_candidate.ai_director_team`.
- Added `shadow_observer.py` and `shadow_observer.schema.json`. The observer uses the P4 pipeline on a deep copy, defaults P3 reach/path checks on, returns deterministic event ID and SHA-256 summaries, and never returns prompt text.
- Observer is strict opt-in (`enabled is True`), fail-open on validation exceptions, and reports explicit no-effects: no plan mutation, no gate mutation, no persistent writes, no provider/vision/video calls.
- Added an integration contract and tests confirming the seam, disabled-by-default behavior, no production hook, and observer isolation.
- P5 observer tests: **8 passed**; production integration contract tests: **4 passed**.
- Historical observer replay: both saved plans remained unchanged; delivery gate unchanged; persistent writes/provider/vision/video calls all zero. Task 972e remains blocked by P0/P1 and has no reconstructed tool-use operation; task 3f29 remains blocked by P1/P3, including missing reach/path evidence.
- **Not live:** production `server.py` was not changed; no feature flag or report sink was installed; live production events observed: **0**. A future live hook and privacy/retention-controlled append-only sink require explicit authorization and separate implementation.
- No production module/hash, task store, plan store, `data/jobs.json`, server process, quota or service state was modified by P5.


## P5 — live integration package staged (not deployed)

- Added a strict fail-open observer report sink (`shadow_sink.py`) with an allowlist that accepts only hashes, bounded stage statuses/counts, safe issue codes and status metadata. It rejects reports that do not prove the source plan and delivery gate stayed unchanged or claim any provider/vision/video/persistent calls.
- Sink writes are serialized with `flock`, files are `0600`, the active file is capped at 1 MiB with three rotated generations (4 MiB total cap), and errors never escape into production flow.
- Generated an exact server integration patch for the observed `server.py` SHA-256 `59dc1901339cb095216edfca22e53c97b5cdd737b7665d35a72c37eff7196b8f`. The patch adds a dynamically read, boolean-only `ai_director_p5_shadow_enabled` config flag, default false, plus the observer hook before the unchanged quality-gate decision.
- Patch applied successfully only in a disposable staging directory and passed AST parsing; production `server.py` was not modified. Candidate tests: 94 passed; existing architecture regression: 36 passed.
- **Production hook remains absent; no live events; no log sink created; no service restarted.** A controlled restart of only the video workbench is required after explicit deployment approval. Full checklist: `P5_LIVE_INTEGRATION_READINESS.md`.


## P5 — production deployment and live verification (supersedes the historical staged-only status above)

- P5 hook and bounded sink were installed in production `server.py`; import-path fix added candidate module directory to `sys.path`. Production server SHA-256: `749916de1b0cc998ef464f1a44c9230fc12a4371c17d42b5ed0df7c12c0067af`.
- P5 feature flag is enabled. Video workbench process after the controlled restart: PID `30541`. Homepage HTTP 200; unauthorized API remains HTTP 401.
- One real post-fix director task produced one allowlisted event in `data/director-shadow.jsonl` with file/lock mode `0600`. The production five-review gate still blocked the test plan; no video job was created.
- Live event ID: `ff3513824a7d489d495088fd29d3cff007f15c7ea41e19663238a95c6413ffca`. Observer status `observed`, shadow status `blocked`; gate unchanged; effects all zero.

## P6 — offline legacy adapter enhancement (candidate only)

- Read scene-zone `props`/`props_here` registry entries and recover only exact items explicitly used as action-beat objects. Ambient details not referenced as objects are not promoted to props.
- Match action-beat object references exactly to registered character IDs/names before treating them as unregistered props.
- Require target anchors only when a recognized tool-target action is present; sanding/tool actions continue to require a target anchor.
- P6 tests cover these cases and preserve blocking behavior for unknown objects and missing tool targets.
- P6 regression tests: **8 passed**; the complete candidate suite: **102 passed**; existing production workbench offline regression: **465 passed**.
- Three saved task snapshots were replayed with strict P3 policy. The coffee-shop plan reports P0/P1 pass, zero mapping diagnostics and overall pass. The two woodworking plans remain blocked: target-side conflict/unresolved facts and tool-holder/required-action issues persist; the plan with a reconstructed tool-use operation also remains blocked for missing reach and tool-path evidence. All three source task and plan hashes remain unchanged. P2 was not needed because the coffee-shop blockers were adapter/registry interpretation defects, not eligible text-only patch targets.
- P6 has **not** been deployed to production; its independent adapter and offline pipeline are called only by P6 tests/replay. The P5-shared adapter was restored exactly to its baseline SHA-256. No service restart, model call, vision/video call or production data write was made during this offline phase.


## P6 — production shadow integration (2026-11-20)

- Added an independent `ai_director_p6_shadow_enabled` boolean to the existing config GET/POST API. Missing/false leaves P6 off; the existing P5 flag remains the parent switch.
- When both flags are true, the already-installed P5 observer injects `run_legacy_plan_p6`; when P6 is false, the original P4 legacy validator remains selected. The existing five-review delivery gate is not modified.
- The bounded sink allowlists and records `validator_profile` (`p4_legacy` or `p6`) without storing prompts, plans, or model output. Observer and sink remain fail-open.
- Added production-wiring tests for observer injection, unchanged source plan/delivery gate, zero external calls, profile logging, and independent boolean flags. Candidate suite: **105 tests, 104 passed, 1 historical exact-base check skipped**. Existing workbench offline regression: **465 passed**.
- Pre-deploy backups: `.deploy-backups/p6-shadow-integration-20261120_232101/`. Exact server and sink diffs are recorded in `P6_PRODUCTION_INTEGRATION.patch`.
- No director task, video job, provider call, vision call or video call was created for this deployment. The first P6 production event must come from the next naturally occurring director completion.


## P6.1 — isolated offline object-reference precision (2026-11-20)

- Added distinct `legacy_adapter_p6_1.py` and `offline_pipeline_p6_1.py`; did not change the P6 adapter or shared production-loaded RuleEngine modules.
- Empty-object markers are no longer treated as props. If an empty marker accompanies an explicit physical interaction, P6.1 keeps it blocking by mapping it to the existing unregistered-object RuleEngine blocker.
- Composite scene-space phrases require traversal evidence before being treated as context. Atmospheric terms are non-blocking only when no physical interaction or physical-noun suffix is present. Registered entities take priority; unknown concrete objects remain blocking.
- P6.1 candidate suite: **119 tests, 118 passed, 1 historical exact-base test skipped**. The existing workbench offline regression remains **465 passed**.
- Four-task replay: the first real P6 production sample and the earlier coffee-shop task pass P0/P1/P3 shadow checks; both woodworking tasks remain blocked for their existing target-side, tool-holder, required-action, reach and tool-path issues. All four task files and plans were unchanged.
- Production boundary: `server.py`, `legacy_adapter_p6.py`, `offline_pipeline_p6.py`, `rule_adapter.py`, production flags, process PID, jobs database and shadow log were not changed. `server.py` contains no P6.1 import. P6.1 was initially offline-only; a subsequent separately approved integration makes it selectable as a second advisory profile beside P6, without affecting delivery decisions.


## P6.1 — production shadow comparison wiring (2026-11-20)

- Added independent boolean config flag `ai_director_p6_1_shadow_enabled`; it defaults false when absent. P5 remains the total parent switch.
- When P6.1 is enabled, each naturally completed director plan is evaluated twice in isolated observer copies: once with P6 baseline and once with P6.1. P6 baseline is automatically included for comparison even if its standalone switch is false.
- The bounded sink now allowlists `p6_1`; each profile receives a distinct event ID derived from validator profile plus the observer event ID, while both retain the same source-plan SHA-256 for pairing.
- A failure in either observer profile is isolated and fail-open; it cannot skip the sibling report or affect the existing five-review gate.
- Candidate tests: **121 total, 120 passed, 1 historical exact-base check skipped**. Existing workbench offline regression: **465 passed**.
- No test director task was created. The integration is enabled for the next naturally occurring director completion. The P6.1 flag is a shadow-only selector; no validator output is connected to approval, plan issuance or video delivery.
