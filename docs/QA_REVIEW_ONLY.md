# Director QA review-only recovery plan

Date: 2026-11-20  
Code status: implemented, offline-tested, and loaded  
Runtime status: **one approved review-only pass completed**  
Provider status: **one `run_check()` visual request; no retry / second pass / adjudication**

## 1. Why normal QA worker resume is unsafe

The normal worker is not a passive reviewer:

- `run_review()` can invoke a second, denser vision pass when the first result is not a pass.
- `auto_adjudicate()` can make another vision call after a non-pass.
- A failed/uncertain record may be converted into an automatic video regeneration through `_director_quality_auto_repair_in_parent()`.
- A pass may queue the automatic merge worker.
- Startup recovery can queue missing reviews and automatically repair pre-existing `fail` / `review` / `uncertain` results.

Therefore the worker must not simply be unpaused for this historical job.

## 2. One explicit review target

The only currently queued review target is:

- Parent: `lv_1795108602529`
- Segment index: `2` (third segment; zero-based)
- Stable canonical segment: `shot_0003`
- Provider task ID / video ID: `task_umqQg1CvOugqerxTtEDpdVBtYVwhWHk5`
- Local file: `outputs/proxy/task_umqQg1CvOugqerxTtEDpdVBtYVwhWHk5.mp4`
- Local SHA-256: `1c2226aec9fdc440e32d4ffb2c349aabdca1a89fd369389dc1cd1c34faa7e7ef`

The saved URL basename exactly matches the provider task ID. The proxy file has already been independently inspected as an H.264 MP4. Review-only uses this local cache and refuses to download a replacement.

## 3. Review-only runtime controls

The mode requires all of the following process settings:

```text
AGNES_PAUSE_DIRECTOR_QUALITY_WORKER unset
AGNES_DIRECTOR_QA_REVIEW_ONLY=1
AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET=lv_1795108602529:2
```

If review-only is set but the exact target is missing or malformed, the worker selects no work. It only selects an already-`queued` record matching the exact parent/segment target; it does not create more QA work or process legacy whole-job QA.

## 4. Strict behavior in this mode

For the one explicit target only:

1. Use the exact existing task-keyed proxy cache; no media download.
2. Extract local timestamped evidence frames and persist them under the existing private evidence directory (`0700` directory / `0600` frame files).
3. Call `run_check()` once. Do not call `run_review()`'s dense second pass or `auto_adjudicate()`.
4. Save the segment QA result and mark it `review_only`.
5. Preserve the parent task's existing `status`, aggregate `director_quality.status`, `merge_status`, `merge_queued_at`, and video segment state.
6. Never call the automatic repair helper, wake the video create scheduler, or wake the auto-merge worker.
7. If the call fails or the process is interrupted, save `uncertain` and do not retry automatically. An interrupted request may already have been billed.

A pass result is evidence only. It does not issue a merge permit or alter the historical parent-level `failed` QA state. P5 remains the independent machine gate, and the existing failed second segment continues to block merge.

## 5. Stage A / P5 evidence handling

Stage A now accepts an existing provider-task proxy cache only when:

- the cache is under the configured outputs root;
- the filename is exactly `<video_id>.mp4`;
- the URL basename is exactly the same `<video_id>.mp4`;
- the path and its ancestors are not symlinks;
- the file is nonempty and resolves inside the outputs root.

This makes the new segment QA manifest/evidence discoverable by Stage A without copying or downloading the video.

## 6. Verification

The following offline test behaviors are covered:

- review-only needs an exact target and picks only that queued segment;
- it can inspect a queued segment even when the legacy submission gate is blocked by a previous fail;
- exact provider-task proxy cache is used; download is not called;
- one `run_check()` call is used, and `run_review()`, `auto_adjudicate()`, auto-repair, create wake and merge wake are not called;
- the parent and aggregate QA/merge states remain unchanged;
- startup recovery does not auto-repair failed segments or create new queued reviews;
- interrupted review-only work becomes `uncertain` without automatic retry;
- Stage A recognizes the exact proxy cache and rejects mismatched filenames.

These tests use fake results and temporary directories. **No live vision call has been made.**

## 7. Current activation boundary

The approved controlled restart loaded review-only mode in workbench PID `25399` with `AGNES_DIRECTOR_QA_REVIEW_ONLY=1` and the exact target `lv_1795108602529:2`. The worker completed one `run_check()` request and saved its result. The segment is now `fail`, so the exact-target queue selector will not run it again. The worker remains alive but idle in its strict single-target mode.

## 8. Completed result (2026-11-20)

- Segment QA status: `fail`; `review_only=true`; `review_passes=1`; no automatic adjudication.
- Checks: `action_completion=fail`, `closing_state=fail`, `continuity=review`; camera motion, composition, and visual artifacts passed.
- Main finding: the scripted plated-food handoff does not appear in the clip. The white porcelain plate and server entry are absent; the handoff sequence is not performed; the final exit direction and tabletop ending differ from the storyboard.
- 11 timestamped evidence frames were persisted. All 11 file hashes match their persisted evidence references.
- The evidence manifest video SHA-256 matches the exact proxy-cache MP4. The incoming boundary frame SHA-256 matches the previous segment's recorded end-frame reference.
- Stage A shadow observation: `data/video_architecture_shadow/stage_a/lv_1795108602529_4123b6df4887f9c6650f13c9.json`.
- Stage A reported `production_mutated=false`, `provider_submissions=0`, `real_model_calls=0`, and `ffmpeg_calls=0` for the shadow observer itself.
- P5 merge gate is `pause`; legacy merge gate is also blocked. Reasons include an earlier segment quality failure and unverified adjacent-segment continuity. The existing parent `merge_status=merged` was preserved; no new merge was queued.
- Parent `status=succeeded`, aggregate `director_quality.status=failed`, `merge_status=merged`, and all three video segment statuses were preserved. No video create, automatic repair, or merge was triggered.

P4 `video_p4_canary_enabled` remains false. No Agnes video creation request is in scope.
