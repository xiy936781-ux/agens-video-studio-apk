# Stage A — Shadow observation result

Date: 2026-11-20  
Status: **completed for the one eligible evidence-backed long-video job**  
Production status: **unchanged; shadow data only**

## Scope and inventory

The read-only inventory found 42 job records, including 10 long-video jobs. Only one long-video job currently has a retained `director_quality_evidence/<job_id>/` directory. Nine historical long-video jobs have no such evidence directory; their old QA labels are not sufficient to reconstruct P5 evidence, so they were deliberately excluded rather than re-reviewed or granted an inferred pass.

Observed job: `lv_1795108602529` — 30 seconds, three segments, Agnes `agnes-video-2.5-flash`, existing Director QA mode 2, legacy continuity enabled. P0's legacy-plan adapter generated stable shadow IDs `shot_0001`–`shot_0003`; the canonical project fingerprint and the source `jobs.json` fingerprint are stored in the observation record.

## Per-segment results

| Segment | Existing state | Legacy QA | P5 shadow QA | Existing evidence |
|---|---|---|---|---|
| `shot_0001` | succeeded | `human_approved` | `uncertain` | 26 referenced evidence frames; on-disk file hashes verified; legacy `evidence_coverage_ok=false` |
| `shot_0002` | succeeded | `fail` | `fail` | 26 referenced evidence frames; video SHA, both pass manifests, frame hashes and on-disk files verified |
| `shot_0003` | succeeded | `queued` | `insufficient_evidence` | No completed QA record, no segment cache file and no per-segment evidence directory |

The first segment's manual approval was not translated into a machine QA pass. Its stored checks include `review`/`uncertain`, and the existing record says evidence coverage is incomplete. The P5 shadow result therefore remains `uncertain`, despite the legacy human approval flag. The second segment's actual `fail` remains `fail`; P5 does not try to repair or re-review it.

The second segment's evidence directory contains more historical frame files than the final QA record references. P5 verified the 26 exact files referenced by the stored first/second-pass manifests; unrelated files were not treated as evidence for that review.

## Legacy vs P5 gate comparison

| Segment | Legacy submission gate | P5 submission gate | Same decision? |
|---|---|---|---|
| `shot_0001` | allow | allow | Yes |
| `shot_0002` | allow | pause — previous segment is not a verified machine pass | **No** |
| `shot_0003` | pause on prior QA failure | pause on prior QA failure | Yes |

The `shot_0002` disagreement is the key Stage A finding. The legacy gate treats `human_approved` as an allowed state. P5 distinguishes human approval from a fully evidenced machine pass and does not silently convert one into the other. This is an intentional conservative difference for review, not an automatic change to the current task.

Merge comparison:

- Legacy `phase3_gate.merge_gate`: `false`.
- P5 `evaluate_merge_gate`: `false`.
- Both therefore refuse whole-video merge. P5 identifies the non-passing first/second records and the missing third-segment quality record as blockers.

## Evidence-chain correction made during Stage A

The production QA's normal pass and dense second pass can legitimately contain the same timestamp and byte-identical frame. They are separate persisted evidence items distinguished by `pass_index` and separate file names. The first P5 implementation collapsed identical `(timestamp, frame_sha256)` pairs across passes, incorrectly counting fewer expected files than were saved.

P5 now validates each manifest against its own `pass_index` group. It still checks every referenced file's real SHA-256, private directory/file permissions, and exact timestamp/hash coverage. A new regression test covers identical frames appearing in both passes. Both existing segment records now pass the P5 evidence-file integrity check; their final QA decisions remain `uncertain` and `fail` respectively.

## Stored observation

Current authoritative observation:

`data/video_architecture_shadow/stage_a/lv_1795108602529_3e3c6e65529e8aa4496589e9.json`

Observation ID: `3e3c6e65529e8aa4496589e9`  
Directory permission: `0700`  
File permission: `0600`  
The observation contains canonical project and source hashes, segment-level P5 quality records, evidence references, legacy/P5 submission decisions, merge decisions and a compact scope inventory. It does not copy video files or evidence images.

An earlier diagnostic observation (`4104b74e3ad192f4fdbb974a`) was retained as an immutable first pass; the record above is authoritative after the missing-quality-record reason was clarified in the P5 merge gate.

## Production safety checks

- `data/jobs.json` SHA-256 was identical before and after observation.
- Five protected production source-file SHA-256 values were identical before and after observation.
- No production source imports `video_architecture`.
- No video/vision model calls, provider submissions, FFmpeg calls, task-state changes or merges were made.
- Workbench was not restarted; final health check is recorded separately in the Stage A completion report.

## Remaining Stage A scope

This is a baseline for the one historical job whose exact QA evidence was retained. It is not a statistical assessment across all jobs or models. The nine historical jobs without evidence directories remain unobserved; they should only enter shadow observation if already-existing verifiable evidence becomes available. Stage A does not authorize production gating, automatic resubmission, auto-repair, or merge changes.
