# Universal AI Video Architecture — Production Cutover Plan

Date: 2026-11-20
Status: **read-only assessment and rollout plan only; no production changes made**

## 1. Current production path (verified from source)

The running workbench still uses the legacy production path:

1. `POST /api/jobs` creates jobs. Its long-video branch currently accepts 30/60 seconds, uses fixed 10-second segments, and rejects Agnes v2.0 for long video.
2. `_video_scheduler_due_job()` and `_video_create_scheduler_once()` control long-video segment creation. The scheduler calls `phase3_gate.segment_gate()` and, when continuity is enabled, waits for the prior segment to finish before calling `video_continuity.prepare_end_frame()`.
3. The prior segment's `end_frame_reference` and the next segment's `continuity_frame_sha256` are persisted in the legacy job record. `video_continuity.load_frame_data_uri()` re-hashes the stored frame before it is reused.
4. `_director_quality_process_segment()` calls the production-imported `director_quality_review_v2.run_review()` with the cached video, the storyboard shot, the preceding end-frame bytes, and a private per-segment evidence directory. The review returns the actual video SHA-256, one/two-pass sampling manifests, frame hashes, persisted evidence-frame names, and legacy review status.
5. `_merge_long_video_job()` calls the existing `phase3_gate.merge_gate()` for director quality mode 2+, then validates the timeline, downloads inputs, runs FFmpeg, and stores `merged_file`, `merged_size`, and `merged_edit_sha256`.
6. There is no independent post-merge whole-video QA record or P5 delivery certificate in the current production path.

`phase3_gate.py` is imported by `server.py` and its functions are called by the scheduler, QA worker and merge path. Its module docstring says “not wired into production”, which is stale relative to the inspected call sites.

## 2. Integration gaps that must be closed first

### 2.1 Two durable task stores

P4 `ExecutionQueue` is a separate JSON-backed queue; production currently stores parent/segment state in the existing jobs store. Directly writing one store and then the other creates a crash window and can duplicate provider submissions.

**Required design:** add a transactional outbox entry to the existing parent-job save under its existing lock. The outbox entry contains the canonical segment ID, immutable request fingerprint, P4 idempotency key and queue-enqueue state. A reconciler submits the outbox entry to P4 `enqueue_many()` and records the returned `task_id`. If it crashes after enqueue but before updating the parent, replay returns the existing task due to the queue's owner-scoped idempotency key and request fingerprint. Do not maintain two independent authorities for provider submission state.

P4 local idempotency does not prove provider-side idempotency. `submitting`, timeout, 5xx and ambiguous responses must remain `needs_review`; never blindly re-submit them.

### 2.2 Stable shot identity

Current production scheduler and QA records are indexed by `segment.index` / `str(index)` and legacy `shot_number`. Before canonical QA records become authoritative, persist a stable canonical ID for every segment at project creation. Preserve that ID through retries and timeline edits. A changed storyboard/project fingerprint must invalidate affected canonical QA records and merge permits.

### 2.3 Continuity is an explicit edge policy

A continuous hand-off and a hard cut are different edit relationships. Persist `continuity.required_from_previous` for each canonical shot. Only required edges need previous-frame extraction and three-way SHA-256 agreement (previous artifact end frame, next QA manifest boundary frame, and next QA record). Hard cuts are explicitly `not_required`; they must not be blocked by a missing end-frame chain.

For every outgoing edge marked continuity-required, extract/save that segment's own end frame before creating its canonical quality record. For the next segment, load and verify the previous frame, then bind its exact hash into the QA manifest and canonical continuity record. Do not depend on the next segment scheduler happening to win a race with the QA worker. Hard cuts explicitly marked `required_from_previous=false` need no frame extraction.

### 2.4 Existing QA statuses need an explicit mapping policy

The legacy worker can produce `pass`, `review`, `fail`, `uncertain`, and `auto_pass_with_warnings`; the legacy merge gate accepts `auto_pass_with_warnings` as a pass state. P5's machine-pass path currently accepts only fully verified `pass` records. Do not silently map `auto_pass_with_warnings` to `pass`. Keep it in review/approval state until a separately defined warning-release policy exists.

### 2.5 Final whole-video QA

The current merge path validates each downloaded segment and the FFmpeg output file, but has no independent post-merge QA bound to the merged output's SHA-256. Before P5 becomes the release authority:

- retain the exact ordered input segment IDs and SHA-256 values used by the merge;
- compute SHA-256 of the final merged file after FFmpeg completes;
- run an independent whole-video QA against that exact file;
- bind the final QA record to the merged-file hash;
- issue/store the P5 delivery certificate only after the input list, output hash, final evidence and QA status all match.

Timeline edits must invalidate the prior merge permit, merged-output QA and certificate. The existing merge fingerprint check is a useful race guard, but the canonical certificate must also bind the input artifact hashes.

## 3. Progressive rollout sequence

### Stage A — shadow observation (no blocking)

For a selected set of completed jobs, build canonical project/segment IDs and P5 records from existing local QA output. Use only existing evidence directories and cached segment files; recompute video/frame hashes locally. Persist shadow decisions separately from `director_quality.segments`. Compare P5 allow/block decisions with `phase3_gate`, but do not change segment scheduling, auto-repair, merge status or user-visible job status.

Acceptance: no missing canonical IDs, no unexplained decision mismatches, all evidence references re-verify, and all timeline edits invalidate stale shadow results.

### Stage B — merge shadow gate

Run `evaluate_merge_gate()` against the exact timeline inputs before legacy merge, but only record its decision. Compare the P5 permit's stable IDs and hashes to `build_timeline_merge_plan()`. Keep the existing merge gate authoritative during this stage.

Acceptance: repeated decisions are deterministic; changed timeline order, changed input hash, missing evidence, a required continuity mismatch, or an uncertain QA record reliably blocks the shadow permit.

### Stage C — one-job submission canary

Only after a separate explicit production-change approval, enable P4 submission for one new low-cost test project. Use the outbox/reconciler; retain the legacy job object as the UI projection. Verify create, poll, recovery, duplicate replay, `needs_review` handling and final status reconciliation. No bulk backfill or automatic model switch.

### Stage D — one-job merge/delivery canary

Only after Stage C is reconciled, enable P5 merge authorization for one selected job. Preserve the legacy gate as a second guard. Run FFmpeg, compute the merged-file hash, run post-merge QA, and verify the certificate against exact ordered inputs. Do not expose the new release state until the certificate is persisted and verified.

### Stage E — gradual expansion

Expand by explicit project flag and measured cohorts. Track queue reconciliation failures, `needs_review` rate, duplicate provider IDs, QA uncertainty, merge-permit mismatches, stale edit detection and certificate failures. Keep a kill switch that disables new P4 submissions/P5 blocking without deleting queue or audit state.

## 4. Rollback rules

- Turn off the per-project architecture flag for new work; do not delete P4 queue records or canonical QA evidence.
- Restore legacy scheduling only for tasks proven not to have crossed the provider-submission boundary.
- Tasks in `submitting` or `needs_review` are reconciliation-only. Never roll them back into `queued` or resubmit them without proving the provider did not create a video.
- Preserve already-known provider `video_id` values and map them to existing parent/segment records before reopening legacy polling.
- Never reuse a merge certificate after a timeline edit or input-file change; mark it stale and re-run QA/merge gates.

## 5. Current authorization boundary

This document is a read-only migration plan. It does not change `server.py`, `phase3_gate.py`, the current jobs store, the production queue, or the running service. Production wiring changes, any real provider submission, and any canary that could consume video/vision quota require explicit authorization first.


## Stage C wiring implementation update — 2026-11-20

The previously described Stage C submission canary remains **not activated**. The user approved production wiring only. The current candidate source now contains the atomic parent/outbox write, P4 queue reconciler, explicit global + per-project submit gates, one-project close/revoke/reconcile routes, restart recovery, and legacy worker isolation. The global feature flag remains false/unset, no production P4 project or queue file exists, and the workbench process has not been restarted. A restart is still required to load the on-disk source; a real Agnes create request requires a separate approval after actual price/credit impact is checked. Details: `docs/STAGE_C_PRODUCTION_WIRING.md`.
