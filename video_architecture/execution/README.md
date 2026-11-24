# P4 — Provider-neutral video execution layer

P4 adds a provider boundary and durable task queue to the canonical project model. The execution core was initially shadow-only. Stage C now wires a deliberately gated `ProductionBridge` into the workbench source: parent/outbox persistence and legacy-worker isolation are implemented, but the running workbench has not been restarted and the global/per-project provider-submit gates remain closed. No real provider request has been sent. See `docs/STAGE_C_PRODUCTION_WIRING.md`.

## Main components

- `contracts.py`: immutable provider-neutral `GenerationRequest`. The request identifies project, stable shot/segment ID, model, prompt, workflow kind, duration or frame profile, and an explicit input mode.
- `planner.py`: converts canonical projects into one generation request per stable shot. It does not infer prompts, split action beats, or silently change durations. A duration outside registered model capability fails closed.
- `adapters/protocol.py`: structural `VideoModelAdapter` interface; `adapters/base.py` provides a provider-neutral HTTP request specification.
- `adapters/agnes.py`: pure Agnes payload translator and response/status parser. It performs no network access. `AdapterRegistry` binds model IDs through each model's `adapter_id` in the capability registry.
- `queue.py`: private JSON task queue with atomic file replacement, hashed owner binding, local idempotency, atomic batch enqueue, claim leases, poll leases, restart recovery, cancellation before submission, explicit ambiguous-submit resolution, and terminal task pruning.
- `service.py`: execution coordinator. It accepts an injected transport callback; provider credentials are passed at runtime and never stored in task records.

## Workflow

```python
from video_architecture.execution import ExecutionQueue, ExecutionService, AdapterRegistry

queue = ExecutionQueue("/private/data/execution/queue.json")
service = ExecutionService(queue, AdapterRegistry.with_agnes_models())

# Canonical project and caller-owned owner token:
tasks = service.enqueue_project(
    canonical_project, "agnes-video-2.5-flash", owner_token,
    workflow_kind="long_video_segment",
)

# A worker claims one task, then calls service.submit(ticket, provider_token, transport).
# Status workers use service.poll_next(provider_token, transport) for one due poll.
```

The provider transport is injected by `ProductionBridge` from the workbench at runtime. The core package itself does not send network requests. All tests inject fake functions, so importing or testing P4 cannot accidentally contact the real provider. Production create remains disabled unless both the global feature flag and an explicit project approval are true.

## Model translation observed in current workbench code

| Model | Workbench-observed create payload | Supported paths represented here |
|---|---|---|
| `agnes-video-v2.0` | `width`, `height`, `num_frames`, `frame_rate`; optional `image` | Short video only; text or image |
| `agnes-video-2.5-flash` | `seconds`, `size=720P`, `mode` | Short video text/keyframe; long segment text/keyframe/reference |
| `agnes-video-2.5` | `seconds`, `size=1080P`, `mode` | Short video text/keyframe; long segment text/keyframe/reference |

2.5 segment bounds (4–12 seconds), output-size defaults, and reference-image counts are observations from the current workbench request builders. They are not asserted as independently verified upstream API guarantees. Provider-side idempotency is recorded as **not verified / not supported by this adapter**; the adapter does not send an idempotency header.

## Queue state machine

`queued → claimed → submitting → submitted → polling → succeeded|failed`

Safe explicit rejection (e.g. 429) may enter `retry_wait` and later return to `queued`. A timeout, connection reset, 5xx ambiguity, or a 2xx response without a valid `video_id` goes to `needs_review`. Restart recovery requeues an expired `claimed` item (provider call not started) but moves `submitting` items to `needs_review`; it never blindly repeats an uncertain create request.

A `needs_review` task may only resume after an owner explicitly provides a confirmed `provider_video_id` or confirms the provider did not create the video. Polling has its own lease and schedule; expired poll leases can be reclaimed because status requests do not create another video.

Local idempotency is scoped to owner + project + segment + model + `request_id`. Replaying the same request returns the existing task. Reusing the same identity with changed request content is an `idempotency_conflict`. This is a local guarantee, not provider exactly-once delivery.

## Security and persistence

- The queue directory is mode `0700`; the JSON file is atomically replaced and mode `0600`.
- Only a SHA-256 owner hash is stored. No API token or auth token is written to the task file.
- Worker create/poll claim tokens are returned only by claim methods, not ordinary `get`/`list_tasks` responses.
- Provider status persists only bounded status/progress/URL and integer error codes; free-text provider messages are discarded. URLs are restricted to HTTPS allowlisted hosts and reject embedded userinfo.
- Only old terminal tasks are eligible for pruning; `needs_review` tasks are retained.

## Validation

`python -m unittest video_architecture.tests.test_execution_layer -v`

Tests cover exact request translation, unsupported capability rejection, stable project-to-segment planning, local idempotency, atomic batch enqueue, concurrent deduplication, claim/poll leases, safe retry vs ambiguous outcomes, restart recovery, manual reconciliation, credential non-persistence, and mocked submission/status polling.
