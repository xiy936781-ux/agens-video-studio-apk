> **Superseded on 2026-11-20:** this document records the earlier fake-transport preflight before production wiring. Stage C production wiring has since been implemented on disk but is not active in the currently running workbench. See `docs/STAGE_C_PRODUCTION_WIRING.md` for the authoritative current status. The global switch remains disabled and no real provider request has been made.

# Stage C — one-job submission canary preflight

Date: 2026-11-20  
Status: **preflight complete; production canary NOT authorized or executed**

## 1. Production integration audit

- `server.py`, `ai_director_task_store.py`, `ai_director_plan_store.py`, `storyboard_director.py`, and `director_ai2_candidate/ai_director_team.py` do not import `video_architecture.execution`.
- A repository-wide Python source scan found no production `ExecutionQueue(...)`, `ExecutionService(...)`, or `AgnesVideoAdapter(...)` construction outside the shadow package/tests.
- No P4 queue/outbox/execution file exists under the active `data/` directory.
- P4 remains an isolated shadow implementation. There is no live worker, no production reconciler and no provider transport attached to it.
- The existing workbench continues to use the legacy scheduler and `jobs.json`. Its service process was not modified or restarted.

## 2. Pure request-build and fake-transport rehearsal

A temporary, isolated one-shot long-video segment was built using the registered `agnes-video-2.5-flash` workbench capability:

- Workflow: `long_video_segment`
- Segment count: 1
- Duration: 4 seconds (minimum represented capability)
- Input mode: text only
- Output size: 720P
- Payload model: `agnes-video-2.5-flash`
- Pure request spec: `POST https://apihub.agnes-ai.com/v1/videos`

The 4-second value is the minimum in the current workbench-observed 4–12 second capability range; it is not a verified price quote. Upstream capability and pricing have not been independently confirmed. The adapter's capability metadata is marked `workbench_code_observed`, not provider-guaranteed.

The execution rehearsal used a temporary directory and fake in-process transport only:

1. enqueue one request (`queued`);
2. repeat the same owner/project/segment/model/request identity and receive a local deduplication (`deduplicated=true`);
3. claim and submit through the fake transport (`submitted`);
4. poll through the fake transport (`succeeded`);
5. verify that fake token and unapproved provider response fields were not persisted;
6. verify queue directory/file modes `0700`/`0600`.

There were exactly two fake transport calls (one fake create, one fake status poll), and **zero real network/provider requests**. The temporary queue was removed after the rehearsal.

## 3. Safety limitations that govern a real canary

- The adapter does not send a provider idempotency header. Provider-side exactly-once submission is unverified; only local enqueue deduplication is implemented.
- An interrupted submit, timeout/reset, 5xx, or ambiguous 2xx response is preserved as `needs_review`; it must not be blindly resubmitted.
- `needs_review` recovery requires explicit reconciliation with a known provider video ID or confirmed provider non-creation.
- Status polling has a separate lease and can be retried without creating another video.
- The current workbench's `jobs.json` and a separate P4 queue are not transactionally coupled. P4's local atomic queue is not a transactional outbox for the production job store.

## 4. Required work before Stage C production authorization

1. Implement a transactional outbox entry in the existing locked parent-job save, with a deterministic canonical segment ID, immutable request fingerprint, local idempotency key and reconciliation state. A failed queue append must not leave an untracked production task.
2. Implement and test an outbox reconciler that maps stable canonical segment IDs to legacy `segments[index]`/`video_id` records without losing the existing UI projection.
3. Add a per-project canary kill switch and ensure the legacy scheduler cannot submit the same segment while the P4 outbox owns it.
4. Inject the provider token only at runtime. Never persist the token, signed URLs or raw provider response in the queue/outbox.
5. Run the existing P4 tests and fake-transport rehearsal before enabling one single new test project.
6. Obtain separate explicit approval for the production wiring and exactly one real provider create request. Confirm the account's spend/credit limit and actual model pricing before submission; the current capability registry does not contain verified pricing.
7. On an ambiguous create result, stop in `needs_review`, search/reconcile the provider task ID, and do not resubmit automatically.

The canary must use a new one-segment test project, not regenerate or reuse an existing production segment. It should use the smallest capability-admitted request described above, but the real price/credit cost must be confirmed before execution.

## 5. Verification completed in preflight

- P4 execution tests: 45/45 pass.
- Fake one-segment request build + enqueue/deduplicate/submit/poll: pass.
- No P4 production imports found.
- No live P4 queue/outbox file found.
- No production source, job record, current P4 queue, or service process changed.

## 6. Decision

**Stage C production canary is blocked pending production-wiring approval and a separate one-request provider-spend approval.** This document is a preflight, not authorization. The existing `lv_1795108602529` job and its already completed segments are not reused for canary submission. Its outstanding QA work remains separate from Stage C.
