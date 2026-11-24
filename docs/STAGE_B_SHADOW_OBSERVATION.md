# Stage B — Exact merge-input shadow comparison

Date: 2026-11-20  
Status: **completed for the Stage A eligible job; merge authorization remains blocked**  
Production status: **unchanged; no merge or downloads performed**

## 1. Exact legacy merge plan

Job: `lv_1795108602529`  
Stage A observation: `3e3c6e65529e8aa4496589e9`  
Corrected authoritative Stage B observation ID: `28c54f97d5ca728102a96366`  
Prior diagnostic observations retained: `e62d76b4b81e53443b05cb6e` and `c0c3191a57f855cf0b3f3566`

The production helper `build_timeline_merge_plan(parent)` was invoked locally against the read-only job snapshot. It returned a valid 30-second plan with three enabled clips, in this exact order:

| Timeline order | Canonical ID | Segment index | Provider task ID | Trim | Local cache |
|---:|---|---:|---|---|---|
| 0 | `shot_0001` | 0 | `task_za0pOAJB6yCmiliKGARniPtZAm2VYb1u` | 0–10s | present |
| 1 | `shot_0002` | 1 | `task_Excz8xMjIkMXlZfieyrt0WgbPqR3VVQT` | 0–10s | present |
| 2 | `shot_0003` | 2 | `task_umqQg1CvOugqerxTtEDpdVBtYVwhWHk5` | 0–10s | proxy cache present |

The selected remote sources all point to the same HTTPS host `platform-outputs.agnes-ai.space`. No signed URL/query parameters were copied into the shadow record.

Current plan fingerprint:

`fe71c55a2e953e3dc80d902bcef323f9f1f15c0a8239fce6ab5e48742535433f`

This exactly matches the job's saved `merged_edit_sha256`. The plan's current clip order/ranges therefore match the stored last-merge edit fingerprint. This fingerprint identifies the timeline edit/source IDs and trim boundaries; it does **not** hash the remote video bytes.

## 2. Exact local input hashes

| Canonical segment | Local SHA-256 | P5 QA artifact SHA-256 | Match |
|---|---|---|---|
| `shot_0001` | `e320693166d13ad3041ae338ce36b38a82934539310fe75311bbfad51d6cb0bc` | same | Yes |
| `shot_0002` | `bc6af47ab7b59ac763b107fab5d48181ee7b15b98be0ec9eda26f7655d89972b` | same | Yes |
| `shot_0003` | `1c2226aec9fdc440e32d4ffb2c349aabdca1a89fd369389dc1cd1c34faa7e7ef` | no P5 QA record | Media bytes available; QA absent |

The first Stage B diagnostic checked only `outputs/segments/<parent>/seg_02.mp4` and therefore initially reported 2/3. A follow-up whole-workspace inventory found the existing task-keyed local proxy cache `outputs/proxy/task_umqQg1CvOugqerxTtEDpdVBtYVwhWHk5.mp4`. Its filename stem exactly matches both the provider task ID and the final component of the saved provider URL. The file is a non-symlink MP4, mode `0600`, size 2,306,925 bytes, SHA-256 `1c2226aec9fdc440e32d4ffb2c349aabdca1a89fd369389dc1cd1c34faa7e7ef`; `ffprobe` reads H.264 1260x720 video and AAC audio, duration 10.144 seconds. No download was performed.

Stage B's resolver now checks the canonical segment cache first, then accepts an existing provider-task proxy cache only when its filename key exactly matches the selected plan's `source_id` and provider URL basename. It rejects symlink paths and records the cache origin/path. With this correction, exact local input hash coverage is **3/3** and no input hash mismatches are present. This proves the local media bytes are available; it does not create a missing QA record or independently prove the remote provider's current bytes still match this local cache.

## 3. Existing merged artifact

The existing parent record reports `merge_status=merged`, points to a file inside the configured `outputs` directory, and records a size of 8,623,823 bytes. The file exists, is not a symlink, and its actual size matches the recorded size.

Actual merged-file SHA-256 observed locally:

`bc546e88ec6238952254159842cfc5423025b00041723612e6dce37805e9055f`

The job record does not contain a previously recorded merged-file SHA-256 to compare against. Stage B records the observed output hash for future comparison; it does not claim that the existing merged file's source bytes have been independently reconstructed or verified. The matching edit fingerprint is useful evidence of the timeline selection, but is not a substitute for all three source-file hashes or a post-merge QA certificate.

## 4. Legacy and P5 authorization comparison

| Check | Result |
|---|---|
| Existing historical merge status | `merged` |
| Current legacy `phase3_gate.merge_gate(parent)` | `false` |
| Current P5 `evaluate_merge_gate(...)` | `false` |
| Current legacy vs P5 decision | Same: both block a new merge |
| P5 merge permit | Not issued |

P5 blocks because:

1. `shot_0001` is `uncertain`, not a fully evidenced machine pass.
2. `shot_0002` has a failed continuity QA result.
3. `shot_0003` has no completed QA record.

The existing historical `merged` status and the current gate result are both preserved. The source snapshot does not establish precisely when the historical merge happened relative to every later QA-state update, so this report does not label the historic file as corrupt or claim it was made under the current QA state. It only says a new merge is not currently authorized.

## 5. Stored observation

`data/video_architecture_shadow/stage_b/lv_1795108602529_28c54f97d5ca728102a96366.json`

- Corrected authoritative observation ID: `28c54f97d5ca728102a96366`
- Directory mode: `0700`
- File mode: `0600`
- Contains the exact ordered selection, provider task IDs, source host, trim boundaries, local/QA hashes (including the matching task-keyed proxy-cache fallback), existing merged output size/hash, current legacy/P5 gate decisions, and zero-side-effect scope counters.
- Repeated runs with the same source snapshot produce the same observation ID. A differing core result cannot overwrite an existing observation; timestamp-only changes reuse the original record.

## 6. Safety verification

- The jobs JSON hash was unchanged across Stage B.
- The five protected production source-file hashes were unchanged.
- No production file imports the shadow package.
- No provider downloads, video/vision calls, FFmpeg, merge execution, job writes or service restarts occurred.
- Stage B is a read-only comparison plus a private shadow-record write. It is not a production authorization or certificate.

## 7. Conclusion and next blocking work

Stage B is complete for this eligible task. The current timeline selection fingerprint agrees with the last saved merge fingerprint, all three selected input byte streams are present locally and have independently computed hashes, and the first two local cache hashes match their P5 QA artifact hashes. A full exact-input permit is still impossible because the third segment has no QA record, while the first two segments do not both have P5 machine-pass status.

The third segment's media bytes are already locally available in the provider-task proxy cache, so no download or regeneration is needed to proceed with QA. The remaining evidence gap is its absent P5 QA record (legacy `director_quality.segments["2"]` is still `queued`). The first two segments also remain non-pass/continuity-blocked. A visual QA run may invoke a vision model and FFmpeg-based evidence extraction; it must remain outside this preflight until separately authorized. Then Stage A/B can be rerun against the resulting evidence. The current production merge remains untouched.
