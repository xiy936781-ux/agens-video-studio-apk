# P2 — Data-driven rule engine

## Rule execution

```python
from video_architecture.rules import evaluate_project
report = evaluate_project(canonical_project, "universal_video_v1")
if report["status"] != "pass":
    # report["issues"] is a stable, machine-readable issue list
    ...
```

`RuleEngine` loads `rule_sets.json`, resolves inherited rule sets, verifies registered validator IDs, checks dependencies, and topologically sorts rules. Each rule has `enabled`, `severity`, `parameters`, and optional `depends_on`. Per-run overrides may adjust only registered rules; unknown rules and invalid configuration fail closed.

## Baseline versus compatibility

- `universal_video_v1`: required project data, stable IDs, hierarchy duration consistency, beat timing bounds, and valid entity/asset references. Full beat-time coverage is optional. No fixed duration, fixed shot count, fixed shot duration, or fixed beat count.
- `agnes_long_video_legacy_v1`: inherits the baseline and adds the existing application's compatibility rules: 30/60-second project duration, 10-second shots, three beats per shot, full contiguous beat coverage, and model-observed segment limits.

The profile is selected by `registry/workflow_profiles.json`; that file references a rule-set ID. Rule dependencies form a DAG and cycles or dangling dependencies are rejected at load time.

## Issue contract

Each issue includes deterministic `issue_id`, `rule_id`, stable `entity_id`, stable `field_path`, `severity`, `message`, `expected`, `actual`, and `remediation`. Field paths use stable IDs (for example `shot:shot_0002.duration_seconds`), not mutable array indexes. Issues are ordered deterministically. Warnings remain visible but do not block; errors and critical issues block.

## Model-aware checks

`model.segment_capability` consumes an explicitly supplied model capability snapshot and the actual segment durations from the canonical project. It records workbench-observed limits; it does not claim that unverified provider documentation or upstream guarantees have been established.

## Integration status

The modular shadow Director converts its current legacy plan into `canonical_project`, runs the selected profile's rule set before independent review, and re-runs the rules after repairs. The result and rule report are retained on the returned shadow plan/checkpoint. The live server continues using the legacy Director and is not affected.
