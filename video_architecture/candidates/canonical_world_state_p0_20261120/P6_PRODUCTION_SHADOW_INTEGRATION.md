# P6 production shadow integration

- P6 is selected only inside the existing P5 advisory observer path. The P5 flag remains the parent kill switch; the independent `ai_director_p6_shadow_enabled` flag defaults to false when absent.
- With P5 true and P6 false, the existing P4 legacy validator remains selected. With both true, `run_legacy_plan_p6` is injected through the observer's validator interface.
- The P5 observer still deep-copies the plan, hashes the source plan and prompt, verifies the caller plan and delivery gate remain unchanged, and reports zero persistent/provider/vision/video effects.
- The bounded sink records the allowlisted `validator_profile` (`p4_legacy` or `p6`) so old and new shadow events are distinguishable. It does not store prompts, plans, or model output.
- Both switches are dynamic configuration booleans. Disabling P5 disables all observer activity; disabling P6 falls back to the original P4 legacy validator.
- No P6 result is connected to five-review approval, plan issuance, task creation, or video delivery. All observer/import/sink exceptions remain fail-open.
- First live P6 event should be observed on the next naturally occurring director completion. No synthetic production task is required.
