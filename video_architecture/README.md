# P0 — Universal contracts and capability registry

Status: isolated foundation, not connected to production. `server.py`, task/plan stores, AI Director and storyboard generator are unchanged. No provider calls or video jobs are made.

- `contracts/project.schema.json` defines the genre/model-independent project structure. It has no global fixed duration, shot count or beat count. IDs are explicit rather than array-index paths.
- `registry/model_capabilities.json` records only behavior observed in current source. `upstream_constraints_verified` is false: application code is not proof of provider guarantees.
- `registry/workflow_profiles.json` captures current 30/60-second and 10-second-segment behavior as a legacy compatibility profile. The three-beat schedule is marked as legacy storyboard behavior, not a universal rule.
- `registry.py` is dependency-free and read-only. Unknown models/profiles fail closed.
- `compat/legacy_plan.py` converts old storyboard dictionaries into the canonical hierarchy. It uses explicit legacy shot numbers or IDs, preserves legacy-only fields in a namespaced extension, and leaves missing beat timing unknown rather than inventing it.

Known code discrepancy: API accepts `agnes-video-v2.0` for short video but blocks it for long video; the AI Director task store accepts only the two 2.5 IDs. Current 2.5 requests use 4–12-second segment bounds, 10-second long-workflow segments, 720P for Flash and 1080P for standard 2.5. These are workbench observations, not independent upstream verification.

Run: `python -m unittest discover -s video_architecture/tests -v`


## Phase status (2026-11-20)

- P0–P5: isolated shadow foundations are implemented; P5 provides evidence-bound segment QA, policy-driven adjacent end-frame hash chaining, merge permits and final delivery certificates.
- P6: offline acceptance matrix added for 8 genre/structure cases and 3 currently registered Agnes video models. The simulated queue → QA → merge-permit → delivery-certificate path passes.
- Production cutover has not been performed. The legacy `phase3_gate.py` remains active in `server.py`; the new `video_architecture` packages are not imported by production.
- Cross-vendor acceptance is not possible yet because no non-Agnes video adapters are registered.

Run architecture tests: `python -m unittest discover -s video_architecture/tests -v`.

## Stage A shadow observation

The read-only observer is in `observability/stage_a.py`. It reads existing job/QA/evidence data and writes only to `data/video_architecture_shadow/stage_a/`. The initial observation is limited to one historical long-video job with retained, verifiable evidence. It does not call models, enqueue work, update jobs, or run FFmpeg. See `docs/STAGE_A_SHADOW_OBSERVATION.md` for the result and `docs/PRODUCTION_CUTOVER_PLAN.md` for later integration stages.

## Stage B merge shadow comparison

`observability/stage_b.py` compares the exact current legacy timeline merge plan to Stage A canonical IDs, local segment cache SHA-256 values (including an exactly task-ID/URL-keyed local proxy-cache fallback), P5 QA artifact hashes, the stored prior merge fingerprint, and the existing merged output's actual size/hash. It never downloads provider video URLs or runs FFmpeg. See `docs/STAGE_B_SHADOW_OBSERVATION.md`.

## Stage C submission canary preflight

P4 has passed a single-shot fake-transport rehearsal but remains shadow-only. No production queue or outbox is deployed. A real canary requires transactional outbox/reconciliation wiring, a project kill switch, and separate explicit production/provider-spend approval. See `docs/STAGE_C_PREFLIGHT.md`.


## Stage C production wiring (implemented, not activated)

`execution/production_bridge.py` connects the gated P4 outbox/queue/reconciler to the workbench source. It is disabled unless both the global config switch and an explicit per-project approval are true. The running workbench has not been restarted, the global flag remains false, and no real provider request has been sent. P4 projects are excluded from legacy create/poll/QA/merge workers; Stage D is still blocked. See `docs/STAGE_C_PRODUCTION_WIRING.md`.

## Director QA review-only recovery

Normal QA worker recovery can run extra vision passes, automatic repair, or merge. `AGNES_DIRECTOR_QA_REVIEW_ONLY=1` plus an exact `AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET=<parent>:<index>` limits review to one already-queued segment, one `run_check()` call, no downloads, no auto-adjudication, no repair, and no merge. It is implemented and offline-tested but is not loaded into the running workbench; the worker remains paused. See `docs/QA_REVIEW_ONLY.md`.
