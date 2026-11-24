# P6 vs P6.1 — retrospective paired replay

- This is an **offline retrospective paired replay**, not a production shadow-log sample.
- The same four saved director plans were independently checked by P6 and P6.1 under the same strict P3 policy.
- Source task files and plans remained unchanged. Provider/vision/video calls: **0**; video tasks created: **0**.
- No production shadow log or production config was written.

## `972ea1d20ac74a768a22953fa123f9e7` (historical state `failed`)
- P6: **blocked**, P1 `blocked`.
- P6.1: **blocked**, P1 `blocked`.
- Resolved issue codes: `[]`.
- New issue codes: `[]`.
- Source task unchanged: **True**.

## `3f29a353810c46379f00c9165c0e9f75` (historical state `failed`)
- P6: **blocked**, P1 `blocked`.
- P6.1: **blocked**, P1 `blocked`.
- Resolved issue codes: `[]`.
- New issue codes: `[]`.
- Source task unchanged: **True**.

## `f68b985052b646ee99edbd13c8d69251` (historical state `failed`)
- P6: **pass**, P1 `pass`.
- P6.1: **pass**, P1 `pass`.
- Resolved issue codes: `[]`.
- New issue codes: `[]`.
- Source task unchanged: **True**.

## `4018cfff7f324e4a8952e31aa4db1590` (historical state `failed`)
- P6: **blocked**, P1 `blocked`.
- P6.1: **pass**, P1 `pass`.
- Resolved issue codes: `["world.legacy_mapping_blocker"]`.
- New issue codes: `[]`.
- Source task unchanged: **True**.

## Summary

- Sample count: **4**.
- Overall transitions: `{"blocked->blocked": 2, "pass->pass": 1, "blocked->pass": 1}`.
- P1 transitions: `{"blocked -> blocked": 2, "pass -> pass": 1, "blocked -> pass": 1}`.

Interpretation: P6.1 changes the latest real coffee-shop director sample from P1 blocked to P1 pass by treating context/environment/empty-object references as non-prop metadata. Both earlier/later coffee-shop samples pass under both versions. The two woodworking samples remain blocked by their target-side/tool-holder/required-action and strict reach/tool-path evidence issues. This is a small, deliberately selected sample and is not sufficient to claim a population-level false-positive rate.
