# Canonical world-state validation — P0 to P6

This directory contains deterministic, provider-free validation and repair candidates. P0-P4 remain shadow-only. The P5 observer and bounded log sink are connected to the production director completion path; P6 can be selected behind its independent `ai_director_p6_shadow_enabled` flag inside that observer. No P0-P6 validator result is wired into the production delivery decision. See `P6_PRODUCTION_SHADOW_INTEGRATION.md`. P6.1 precision improvements live in separate `legacy_adapter_p6_1.py` / `offline_pipeline_p6_1.py` modules and can be selected as a second advisory profile beside P6 using `ai_director_p6_1_shadow_enabled`.

## P0 — canonical world state

Stable entity IDs, immutable fact registries, explicit coordinate frames, anchors and provenance. Every action beat carries object/actor snapshots. Hand occupancy, object holders, visible pickup/release/handoff, location continuity and required tool-target bindings are validated. Unknown physical facts remain unresolved rather than guessed.

## P1 — read-only legacy adapter

`legacy_adapter.py` converts the legacy Story Bible and action beats to canonical snapshots. Explicit possession language is required; hover/preparation is not possession. Equal-authority orientation conflicts, unresolved hand/tool ownership and unregistered physical objects remain blocking.

P6 provides an isolated offline adapter in `legacy_adapter_p6.py` and `offline_pipeline_p6.py`; it does not replace the P5-shared `legacy_adapter.py`. The P6 candidate extends mapping conservatively:

- Normalize zone `props` and `props_here`; recover a zone-listed prop only when the exact name is used as an action-beat object. Unreferenced atmosphere such as rain drops is not promoted to an entity.
- Match action object values exactly against registered character IDs/names before flagging an unregistered prop.
- Require a target anchor only for a recognized tool-target action. Sanding/tool-target actions still require a valid target anchor; unknown objects still block.
- Tests in `tests/test_p6_adapter_enhancement.py` protect all of these boundaries. `replay_p6_adapter.py` runs the separate P6 pipeline against a saved snapshot without modifying it.

## P2 — atomic repair transactions

`repair_transaction.py` accepts strict compare-and-set patches against an immutable base hash. Only allowlisted text and per-hand state fields are writable. Story Bible, entity identity, canonical facts, object identity and derived snapshots cannot be patched. Entire batches are preflighted and revalidated on a private copy; failures roll back.

P2 was not used in the P6 replay because the blockers were caused by adapter/registry interpretation, not writable shot-text defects. Existing P2 transaction tests still pass.

## P3 — evidence-gated physical feasibility

`physical_feasibility.py` checks touch/support/grip, measured reach, tool paths and timing budgets. A P3-enabled tool-use action requires matching reach and path evidence in a registered coordinate frame. Missing geometry blocks; it is never presumed valid. P3 remains opt-in.

## P4 — unified offline pipeline

`offline_pipeline.py` converts and validates the plan through P0/P1 and optional P3, with optional P2 patch replay on a private copy. No task file, production plan, database, provider or service is modified.

## P5 — production shadow observer (live)

P5 is installed after `run_ai_director()` returns and before the existing five-review delivery gate is read. `ai_director_p5_shadow_enabled` is dynamically enabled. The observer uses a deep copy and fail-open behavior; its output cannot change plan content, five-review decision, delivery eligibility or quota. The bounded sink stores hashes and allowlisted issue summaries only.

Production `server.py` SHA-256 after the import-path fix: `749916de1b0cc998ef464f1a44c9230fc12a4371c17d42b5ed0df7c12c0067af`. One real post-fix production event has been verified; see `P5_INTEGRATION_CONTRACT.md` and `replays/SHADOW_OBSERVER_REPLAY_REPORT.md`.

## P6 — adapter improvement replay

`replay_p6_adapter.py` performs a read-only replay on three saved director plans under a strict P3 policy. The coffee-shop plan's seven P1 mapping blockers are reduced to zero and P0/P1 pass; two woodworking plans retain their target-side/tool/physical evidence blockers. All source task and plan hashes remain unchanged. See `replays/P6_ADAPTER_REPLAY_REPORT.md`.

## Run tests and replays

```bash
python -m unittest discover -s video_architecture/candidates/canonical_world_state_p0_20261120/tests -v
python video_architecture/candidates/canonical_world_state_p0_20261120/replay_p6_adapter.py
```
