# Long-video create queue and adaptive polling

This candidate changes long-video creation from synchronous, back-to-back POSTs to a durable, single-worker queue.

## Queue behavior

- The parent job and all segment placeholders are atomically persisted before any upstream create request is made.
- One process-wide worker submits at most one segment create request at a time. The default minimum interval is 60 seconds and is shared by all long-video jobs.
- The interval can be configured with `AGNES_VIDEO_CREATE_INTERVAL_SECONDS`. Keep it at or above the create rate permitted for the active Agnes account; the 60-second default is intentionally conservative because the account plan is not known by the application.
- `video_create_scheduler.json` stores the last create-attempt timestamp so a restart does not reset the global throttle.
- A segment with a returned `video_id` is never submitted again by the queue.

## Failure policy

- HTTP 429 enters `retry_wait`. The scheduler honors `Retry-After` (seconds or HTTP-date) and never retries sooner than exponential fallback delays of 60, 120, 240, 480 seconds (with a 900-second cap). There are at most five automatic create attempts per segment.
- Other definitive HTTP 4xx responses become `failed`. A user can manually retry only a failed segment with no `video_id` through `POST /api/jobs/<parent_id>/retry/<segment_index>`.
- Timeouts, connection failures, malformed success responses without `video_id`, and HTTP 5xx become `needs_review`. They are not retried automatically or by the manual retry endpoint because Agnes may have accepted the request before the response was lost. Reconcile the upstream task before taking further action.
- If the process restarts while a segment is `creating`, startup changes it to `needs_review`; it does not risk creating a duplicate.

## Adaptive status polling

- Each long-video GET polls at most one eligible segment, guarded by a process-wide poll lock.
- After a poll attempt, the next poll delay grows 10, 20, 40, then 60 seconds (capped at 60 seconds). The client continues to refresh local status, but the server avoids repeated upstream requests until each segment is due.
- Poll results are merged into the latest persisted parent record. Queue metadata and IDs written concurrently by the create worker are preserved.

## Persisted files and rollout

- Segment states and IDs are stored in `data/jobs.json`.
- Global create pacing is stored in `data/video_create_scheduler.json` (mode 0600).
- The scheduler starts only when this candidate's `server.py` is launched as the application process.
- This directory is an isolated candidate. Offline tests do not use Agnes credentials or call Agnes. No production deployment, process restart, or real generation is part of candidate validation.
