# P5 production shadow integration contract

Status: **deployed and live-verified** (updated 2026-11-20).

## Actual production integration

Production status: **live hook installed**.

- `server.py::_process_ai_director_task()` runs the shadow observer immediately after `ai_director_team.run_ai_director(...)` returns and before the existing `ai_quality_gate` read.
- The live hook is guarded by the dynamic boolean config `ai_director_p5_shadow_enabled`; the current production value is `true`.
- Before package import, the hook adds `video_architecture/candidates/canonical_world_state_p0_20261120` to `sys.path`. The missing path was the cause of the first live test's `ModuleNotFoundError`; the follow-up patch is `P5_IMPORT_PATH_FIX.patch`.
- P5 remains advisory-only and fail-open. It cannot modify the director plan, review gate, task state, plan issuance, video jobs or quota accounting.
- Production `server.py` SHA-256 after the import-path fix: `749916de1b0cc998ef464f1a44c9230fc12a4371c17d42b5ed0df7c12c0067af`.

## Observer contract

`shadow_observer.observe_completed_plan(plan, prompt, enabled=..., p3_policy=...)`:

- Returns before validation unless `enabled is True`.
- Runs P0-P4 on a deep copy; it does not mutate the caller plan or delivery gate.
- Defaults to a strict P3 policy requiring reach and tool-path evidence for each reconstructed tool-use operation.
- Returns deterministic event identity, source/prompt SHA-256, stage status/count summaries, and sanitized issue codes; it stores no prompt or plan text.
- Contains validator exceptions and reports `observer_error` (fail-open).
- Declares no plan mutation, persistent writes, provider calls, vision calls or video calls. The separate sink only writes a minimized allowlisted report.

## Live verification

- First post-fix real director task: `f68b985052b646ee99edbd13c8d69251` (five-review gate blocked; no video job created).
- Live production events observed: **1**.
- Event file: `data/director-shadow.jsonl`; event ID: `ff3513824a7d489d495088fd29d3cff007f15c7ea41e19663238a95c6413ffca`.
- Event recorded observer status `observed`, shadow status `blocked`, production outcome `blocked`; delivery gate unchanged; only issue code `world.legacy_mapping_blocker`.
- Log and lock file permissions: `0600`; record passes the allowlist schema.
- Service after restart: PID `30541`; homepage HTTP 200; authenticated config read confirmed the flag remains true.

## Storage/privacy controls

- Active log limit 1 MiB; three rotated generations; 4 MiB total cap.
- Appends use exclusive `flock`; sink errors are swallowed by the fail-open hook.
- Only hashes, bounded stage statuses/counts, safe issue codes, status and timestamp are retained.
- No prompt, plan body, title, location, token or full exception text is written.

## Scope and limitations

P5 has been verified end-to-end for one real director task. The normal five-review gate remains authoritative: the test task was rejected by that gate. P5 did not approve it or create a video task. P6 adapter work remains an offline candidate and is not imported into the production worker.
