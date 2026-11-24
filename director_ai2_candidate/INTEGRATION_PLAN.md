# AI Director 2.0 integration checklist (not deployed)

1. Add a separately versioned plan API using `run_ai_director`; do not silently switch the production endpoint.
2. Keep generated plans server-side under an authenticated, expiring opaque `plan_id` bound to the user/session. The browser must submit that `plan_id`, not a mutable verdict object. Server-side revalidate the full shot/state schema and stored reviewer outcomes; never trust a browser-supplied `ai_quality_gate` or review history alone.
3. Replace the semantic keyword gate for AI 2.0 plans with the five-reviewer gate. Keep structural checks, bounds, authentication and schema checks in Python.
4. Persist every role output summary, all five reviewer findings per cycle, applied field patches, fingerprints, stop reason, and final verdict. Continue excluding keys and raw credentials.
5. Preserve original creative intent and user-supplied character bible as immutable inputs to repair.
6. Integrate Phase 3 evidence QA at segment completion. A non-pass or missing QA result pauses the next segment and merge. A restart-interrupted QA call becomes uncertain/review and is not blindly replayed.
7. Add a dedicated browser review panel showing each reviewer, issue, shot/field, evidence, repair and convergence history.
8. Run the historical and synthetic regression suite, then test with mocked video files and mocked AI responses. Live model planning and real video generation are separate explicitly approved stages.
9. Before production deployment: back up changed files, compare hashes, run full offline tests, deploy only the AI 2.0 files, and restart only the 8090 studio service after explicit approval.
