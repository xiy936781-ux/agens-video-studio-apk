# P5 production shadow integration — live status

Status: **deployed and verified end-to-end** (2026-11-20).

## Production state

- `server.py` SHA-256: `749916de1b0cc998ef464f1a44c9230fc12a4371c17d42b5ed0df7c12c0067af`.
- Baseline before the import-path fix: `913b04fe24ff6caf05332bac958a255c34a97a268dc74fb18c6f94b71a0a006b`.
- Director module SHA-256: `897d3e39aa43ef4067a2c7e84ca9c2e15d421068fe1e06f6c01a8c44c34d7c02` (unchanged).
- Video workbench process after the authorized restart: PID `30541`; homepage HTTP 200; unauthenticated jobs API HTTP 401.
- Dynamic config `ai_director_p5_shadow_enabled`: `true`.
- `data/jobs.json` SHA-256: `6e8b8110372aa7ae15ed3ad3ba5718ae881297f486fe96ee91d156e3198d5431` (unchanged).

## Live verification

The first test attempt exposed an import-path defect (`ModuleNotFoundError: offline_pipeline`); the hook swallowed it fail-open. `P5_IMPORT_PATH_FIX.patch` corrected the import path. The second post-fix test produced one real event in `data/director-shadow.jsonl`, with observer status `observed`, shadow status `blocked`, and delivery gate unchanged. The test task itself remained blocked by the normal five-review gate; no video job was created.

- Event ID: `ff3513824a7d489d495088fd29d3cff007f15c7ea41e19663238a95c6413ffca`.
- Log and lock modes: `0600`.
- Event contains only hashes, stage statuses/counts, a bounded issue code and status metadata.

## Runtime safety

The P5 observer runs on a deep copy and is fail-open. It does not modify task plans, review gates or video jobs. The sink is bounded (1 MiB active, three rotated generations, 4 MiB total), flock-serialized, permission-restricted, and allowlists report fields. No model, vision or video calls are made by the observer/sink.

## Rollback

A pre-fix production backup is retained at `server.py.p5-import-fix-predeploy_20261120_223821.bak`; the pre-P5 integration backup is `server.py.p5-predeploy-20261120_222134.bak`. If rollback is required, first disable the feature flag through the authenticated config endpoint; do not restore or restart without explicit authorization.

P0-P4 and P6 remain offline candidate logic; only the P5 observer/sink is connected to the production completion path.
