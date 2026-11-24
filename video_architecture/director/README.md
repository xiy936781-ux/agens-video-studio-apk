# Modular AI Director — P1 shadow implementation

This package is a mechanical responsibility split of `director_ai2_candidate/ai_director_team.py`.

| Module | Responsibility |
|---|---|
| `roles.py` | Role order, field ownership, schemas, prompts and model text endpoint constants |
| `provider.py` | Provider-call boundary and response JSON decoding |
| `normalization.py` | Plan normalization, role-output application and beat schedule normalization |
| `validation.py` | Deterministic state, camera, story-beat and delivery checks |
| `planning.py` | Story Bible, screenplay, storyboard and per-shot creative role orchestration |
| `reviews.py` | Independent reviewer normalization, issue grouping and review vectors |
| `repairs.py` | Scoped patching, coverage accounting, state reconciliation and repair loop |
| `issue_protocol.py` | Stable-ID issue normalization, grouping, patch authorization and before/after coverage |
| `orchestrator.py` | End-to-end stage/checkpoint orchestration |
| `errors.py` | Stable exception types |
| `__init__.py` | Public compatibility facade (`run_ai_director`, exception and role symbols) |

## Migration rules

- The legacy implementation remains the production implementation. `server.py` still imports `director_ai2_candidate.ai_director_team`.
- No live API call is made at import time. Provider calls only occur through the injected `call_fn` passed to `run_ai_director`.
- The extracted helper functions and role configuration retain source parity; `source_parity.json` records their source-function hashes. The P2 rule-engine integration deliberately extends the modular orchestrator while preserving its callable signature. The full 106-case suite can be replayed against this shadow package with `python video_architecture/tests/run_legacy_suite_against_modular.py`.
- This is a structural split, not yet the policy migration. Legacy fixed-duration and fixed-beat assumptions remain visible and must move to workflow profile inputs in a later P1/P2 compatibility pass before production cutover.
- P3 adds stable-ID review findings and repair contracts. The numeric shot index is now only a legacy compatibility locator; repair patches are constrained by entity and allowed field roots and must demonstrate actual before/after changes.
- Production cutover requires separate approval after parity/regression evidence.
