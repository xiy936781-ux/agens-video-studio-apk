# Stage C — P4 production wiring (disabled; no provider request)

Date: 2026-11-20  
Implementation status: **code and isolated validation complete**  
Runtime activation: **pending an approved workbench restart**  
Provider canary: **not created, not approved, not submitted**

## 1. Scope actually implemented

The user approved production wiring only and expressly excluded real Agnes video requests. The implementation therefore connects the P4 shadow execution layer to the existing workbench, but leaves both global and per-project provider-submit gates closed by default.

### Transactional parent outbox

- A new P4 canary project is one long-video parent with exactly one 4–12 second text-only segment.
- The canonical segment ID is `shot_0001`; the request ID and request fingerprint are deterministic and bind parent ID, segment ID, model, prompt, duration and P4 schema revision.
- The outbox persists the prompt SHA-256 and request fingerprint, not a second clear-text copy of the prompt.
- Parent, segment and outbox intent are persisted together in one `_jobs_lock` protected atomic `jobs_save()` of `jobs.json`, before any P4 queue entry can be created.
- A reconciler materializes approved outbox intent into `data/video_execution_v2/queue.json`. If the process stops after queue append but before the parent receives `queue_task_id`, recovery finds the existing queue row only within that project's owner namespace and only when both the idempotency key and immutable request fingerprint match.
- Repeated reconciliation is locally idempotent. This is not provider-side exactly-once: Agnes idempotency support remains unverified.

### Two-key create authorization

A real create requires both:

1. Global config `video_p4_canary_enabled == true`.
2. The exact P4 project has `provider_submission_approved == true` through its authenticated approval route.

New P4 project creation is itself unavailable while the global flag is false. Creating a P4 project while it is true still leaves project approval false and cannot enqueue or submit until the separate per-project approval route is used.

`/api/config` writes to the global canary flag are serialized against the complete P4 worker cycle. Disabling the flag waits for an already-running create cycle to finish, then prevents the next create. The legacy scheduler and P4 share `_video_create_lock` as well as the persisted global create interval, preventing parallel create attempts from bypassing the throttle.

### Legacy worker isolation

P4-owned parents are excluded from legacy create recovery/scheduling, legacy status polling, director QA selection/recovery, character-consistency selection/recovery, automatic merge selection/recovery, legacy retry, timeline edit and merge. The ordinary GET job endpoint returns the persisted P4 parent projection rather than starting a legacy poll. P4 is not merged in Stage C; it remains marked `p4_stage_d_pending` until Stage D is designed and separately authorized.

### Reconciliation and recovery

- A provider `video_id` is copied to the segment and a legacy-compatible child job projection.
- Only HTTPS URLs from `ALLOWED_DOWNLOAD_HOSTS` are accepted into the parent segment.
- Poll results are sanitized by the Agnes adapter before persistence: free-text provider messages and string error codes are discarded; only bounded status/progress/URL and integer error codes are retained. URLs are restricted to HTTPS allowlisted hosts and reject embedded userinfo.
- Queue state is projected to legacy UI fields under `_jobs_lock`.
- On restart, expired pre-submit claims can be safely requeued; interrupted `submitting` entries become `needs_review` and are never blindly resubmitted.
- `needs_review` requires an explicit reconciliation with a confirmed provider video ID or an explicit confirmation that the provider did not create the video.
- Revoking project approval cancels a `queued`, `retry_wait` or `claimed` task under the queue lock. Once the queue reaches `submitting`, revocation is refused because provider acceptance may already have occurred.
- The global switch pauses queued work without cancelling it; the project approval revoke cancels only work that has not crossed the submission boundary.
- A project can be closed only when no submit is approved and the queue state is terminal (`succeeded`, `failed`, or `cancelled`). Unresolved `needs_review` cannot be closed.

## 2. Authenticated route contracts

All routes below use the existing `/api/` authentication guard.

**Create a P4 project** (global switch must already be true):

```json
{
  "prompt": "A small red paper boat crossing a calm pond at sunrise.",
  "model": "agnes-video-2.5-flash",
  "target_seconds": 4,
  "execution_engine": "p4"
}
```

This creates one outbox-backed segment with project approval false. The response includes the new project ID and `execution_v2` state. Only one unclosed P4 canary project is admitted at a time.

**Approve exactly one create** at `/api/jobs/<project_id>/execution-v2/approval`:

```json
{
  "approve_provider_submission": true,
  "confirm_project_id": "<exact-project-id>"
}
```

Approval is rejected unless the global switch is true and the supplied project ID exactly matches the path. Re-approval after a queue task or provider ID exists is rejected.

**Revoke before provider submission** at the same route:

```json
{
  "approve_provider_submission": false,
  "confirm_project_id": "<exact-project-id>"
}
```

A queued/claimed task is cancelled atomically; a task that has crossed into `submitting` cannot be cancelled by this route.

**Resolve an ambiguous submit** at `/api/jobs/<project_id>/execution-v2/reconcile` with exactly one of the following:

```json
{
  "provider_video_id": "<confirmed-provider-video-id>",
  "confirm_project_id": "<exact-project-id>"
}
```

or

```json
{
  "confirmed_not_created": true,
  "confirmation": "PROVIDER_CONFIRMED_NOT_CREATED",
  "confirm_project_id": "<exact-project-id>"
}
```

The second form is an explicit instruction to resume a create after external confirmation. It is never inferred from a timeout or missing response.

**Close a terminal canary** at `/api/jobs/<project_id>/execution-v2/close`:

```json
{
  "close_canary": true,
  "confirm_project_id": "<exact-project-id>"
}
```

## 3. Runtime activation boundary

- The on-disk code has been updated and imported successfully in a separate Python process; import does not start the worker or create a queue.
- The currently running workbench process (PID `5562`, port `8090`) was not restarted and therefore still has the old code loaded. The new routes and worker are not active in that process yet.
- The config flag remains false/unset, no production P4 project was created, no `data/video_execution_v2/queue.json` was created, and no real provider transport was invoked.
- A controlled workbench restart is required to load the new source. That restart was not included in the approval and was not performed.
- After restart, the P4 worker starts but remains idle. It will not create a queue or send a request without the global and per-project gates.

## 4. Canary cost boundary

The smallest current workbench-observed request is a 4-second, 720P, text-only `agnes-video-2.5-flash` segment. The adapter constructs `POST https://apihub.agnes-ai.com/v1/videos`, but current upstream pricing and provider-side idempotency are not independently verified. Do not enable the global flag and approve a project until the actual account price/credit impact is confirmed. The user must separately authorize the real provider create; this implementation approval is not that authorization.

## 5. Tests

All provider calls in tests use in-process fake transports. The tests cover:

- no queue or provider call with either authorization gate closed;
- outbox atomicity contract and stable canonical ID/request fingerprint;
- recovery from the queue-written / parent-link-not-yet-written crash window;
- revoke during that crash window cancels the task before submit;
- global pause preserves queued work; re-enabling resumes the same idempotent queue item;
- shared legacy/P4 create mutex defers P4 without consuming a second create;
- one create followed by status polling and UI projection;
- timeout/5xx ambiguity remains in `needs_review` and is not blindly retried;
- provider URL allowlist enforcement;
- old create/status/QA/consistency/merge workers skip P4 projects;
- P4 queue permissions `0700`/`0600` and non-persistence of provider token / unapproved provider response fields.

Final full regression results after the implementation:

- Video architecture suite: **171/171**.
- Legacy Director modular-compatibility suite: **106/106**.
- Phase 3 QA suite: **14/14**.
- Workbench offline suite: **464/464**.
- `compileall`: pass.
- 13 JSON contract/registry/fixture files parse successfully. The Python `jsonschema` package is not installed, so semantic JSON Schema validation has not yet been run.

All tests used temporary directories/fake transports for P4. They do not make a real provider request. These checks should be rerun before runtime activation.

## 6. Explicit non-goals

No real Agnes create/poll request, no vision QA request, no FFmpeg merge, no Stage D delivery certificate, no existing historical job migration, and no automatic migration of legacy jobs to P4.
