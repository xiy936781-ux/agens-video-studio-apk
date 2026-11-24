# AgnesVideo AI Director 2.0 — isolated candidate

Status: **candidate only; not imported by the production server**.

## Design

The same Agnes 3.0 Flash text model is invoked as separate, task-scoped roles: story architect, screenwriter, storyboard director, action director, continuity supervisor, cinematographer, and prompt engineer. Five independent reviewers then examine the plan from story, action, continuity, cinematography, and video-generation-feasibility perspectives. A repair director receives their structured findings and may return only field-scoped shot updates.

This is a multi-agent workflow, not five names in one prompt: each role receives a distinct system instruction and a separate model call. Reviewers receive the plan and original brief, not one another's answers. A clean pass requires all five reviewers to return `pass` with no issues.

## AI vs. program responsibilities

- AI makes semantic and creative decisions: narrative quality, action observability, physical continuity, camera language, prompt clarity, and repair selection.
- Python performs deterministic integrity work only: JSON parsing, required-field/type/timing validation, allowed-field patch application, fingerprints, history persistence, and fail-closed gate aggregation.
- The existing Python keyword preflight is retained only as a diagnostic snapshot during compatibility analysis. It is explicitly **not** the AI 2.0 semantic verdict and cannot override the independent AI review gate in this candidate.

## Repair convergence

There is no fixed number of repair rounds. After each targeted repair, the five reviewers are run again. The workflow stops when all pass, when the plan repeats/does not change, when a repair is invalid, or when the aggregate severity/score vector fails to improve. This prevents endless rewrites without using API quota as the stopping rule. No result other than all-reviewer pass can authorize delivery.

## Structured continuity contract

Every shot must carry:

- `scene_id`, `zone_id`, and `camera_position` as distinct fields;
- `world_state_before` and `world_state_after` snapshots;
- three `action_beats` with exact 0–2, 2–7, and 7–10 second windows;
- each beat's `subject`, `action`, `object`, `visible_result`, and `world_state_delta`;
- existing `state_contract`, opening/closing states, and transition description.

A camera position or framing change must not be interpreted as a character or location move. Actual entity movement must be represented in the before/after state and the route/transition description.

## Existing video QA work

`../phase3_candidate/director_quality_review_v2.py` and `../phase3_candidate/phase3_gate.py` are existing isolated candidates and are the proposed foundation for generated-video evidence QA. They are not wired into production. Their current scheduler integration plan must be reviewed with the current production files before any deployment; in particular, AI QA should gate the next segment rather than only run after every segment has already been generated.

## Test and privacy boundary

- `tests/` uses fake model responses. Running tests does not invoke Agnes, generate video, or change jobs/tokens.
- `fixtures/historical_cases.json` contains a metadata-only extract from the director audit log. Original creative prompts and complete storyboards were not recorded there, so the fixture explicitly does not pretend to reconstruct them.
- This directory does not change `server.py`, `storyboard_director.py`, `director_preflight.py`, `director_quality_review.py`, `index.html`, `data/jobs.json`, credentials, or running processes.

## Production integration is a separate change

Before deployment, the server must gain a new AI 2.0 plan endpoint/adapter, validate `ai_quality_gate` server-side (not trust client status), persist complete review history, and preserve strict fail-closed delivery. The scheduler must integrate the Phase 3 per-segment gate so only a segment with evidence-backed `pass` unlocks the next one. UI changes must expose the complete review record and keep video creation behind explicit user submission. None of that is changed by this candidate build.
