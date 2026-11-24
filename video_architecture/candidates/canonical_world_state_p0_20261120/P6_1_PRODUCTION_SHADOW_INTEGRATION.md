# P6.1 production shadow comparison integration

## Runtime behavior

- `ai_director_p5_shadow_enabled` is the parent kill switch. When false, no P5/P6/P6.1 shadow validation is performed.
- `ai_director_p6_1_shadow_enabled` is an independent child selector. When true under P5, the existing P5 observer evaluates each completed director plan with both P6 and P6.1.
- P6 baseline is run even if `ai_director_p6_shadow_enabled` is false, so P6.1 can never produce an unpaired comparison sample. If the P6.1 flag is false, existing P6 behavior is unchanged.
- Each validator gets its own deep copy through `observe_completed_plan`; each report independently proves unchanged source plan and delivery gate, and zero persistent/provider/vision/video effects.
- The bounded JSONL sink records `validator_profile` as `p6` or `p6_1`, with profile-specific event IDs. The same `source_plan_sha256` pairs the two reports.
- Each profile is isolated under its own exception boundary. A P6.1 import/validation/logging error cannot affect P6, and neither can affect the director's existing quality gate.

## Files

- Production hook/config: `server.py`
- Allowlisted profile sink: `shadow_sink.py`
- P6 baseline: `offline_pipeline_p6.py`
- P6.1: `offline_pipeline_p6_1.py` and `legacy_adapter_p6_1.py`
- Wiring tests: `tests/test_p6_production_wiring.py`, `tests/test_shadow_sink.py`
- Deployment diff: `P6_1_PRODUCTION_SHADOW_INTEGRATION.patch`
- Deployment facts and hashes: `P6_1_PRODUCTION_SHADOW_INTEGRATION.json`

## Safety boundary

P6/P6.1 results are observational only. No rule result is connected to five-review approval, repair commits, plan issuance, video task creation, or video delivery. No task is created by deployment. P5 remains the parent off switch; P6.1 can be disabled independently through the existing authenticated config API without a restart.
