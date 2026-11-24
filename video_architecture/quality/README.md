# P5 — Evidence QA and final delivery gates

P5 adds a provider-neutral, evidence-bound QA protocol. It is a **shadow layer**: it does not import the production server, write production job state, run FFmpeg, contact vision services, or perform a merge.

## Components

- `contracts.py` adapts the existing evidence-first `director_quality_review_v2` result into a stable `entity_ref` quality record. Array positions and `shot_number` are not entity identity.
- A machine `pass` is accepted only when the QA checks all pass, the QA artifact hash equals the actual source artifact hash, the sample timestamps match their frame hashes, persisted evidence files cover every reviewed frame, their on-disk bytes are re-hashed at ingestion and every gate evaluation; the evidence directory must remain private (`0700`) and evidence files private (`0600`), and the legacy result explicitly reports evidence coverage and no delivery block.
- If a normal pass plus a dense second pass was used, evidence from both passes is verified against `first_pass_evidence_manifest` and `evidence_manifest`, grouped by their persisted `pass_index`. The same timestamp and identical frame hash may legitimately appear in two distinct passes; each pass/file is verified separately and must not be collapsed into a single global set.
- Cross-segment end-frame chaining is policy-driven by the canonical shot's `continuity.required_from_previous`; it is not imposed on every edit. When the edge requires continuity, the current record must carry the prior segment ID and the exact previous end-frame SHA-256, the QA manifest's boundary-frame hash must match, and the merge gate compares it against the preceding segment's `artifact.end_frame_sha256`. If a transition is explicitly a hard cut/non-continuous edge, its record is `not_required` and does not require end-frame extraction. Missing or mismatched evidence on a required edge downgrades the record to `uncertain` or blocks merge.
- `gates.py` provides pure submission, merge, and final-release gates. A merge permit binds ordered stable segment IDs, input artifact hashes, and each immutable QA record hash. A delivery certificate binds the permit, exact merge inputs, merged output hash, and a separate post-merge project QA record.
- JSON Schemas: `contracts/quality_record.schema.json`, `contracts/merge_permit.schema.json`, and `contracts/delivery_certificate.schema.json`.

## Integration seam (not connected)

The caller runs the current QA engine with a private `evidence_dir`, then adapts the output:

```python
continuity_policy = canonical_shot["continuity"]
if not isinstance(continuity_policy, dict) or type(continuity_policy.get("required_from_previous")) is not bool:
    raise ValueError("each non-first shot needs an explicit continuity edge policy")
continuity_required = continuity_policy["required_from_previous"]
record = adapt_legacy_quality_result(
    project_id,
    canonical_shot_id,
    actual_video_sha256,
    legacy_review_result,
    previous_segment_id=previous_canonical_shot_id,  # omit for first segment
    continuity_required=continuity_required,
    artifact_end_frame_sha256=(current_segment_end_frame_metadata["sha256"]
                               if next_edge_requires_continuity else None),
    previous_end_frame_sha256=(previous_segment_end_frame_metadata["sha256"]
                               if continuity_required else None),
    evidence_dir=private_evidence_directory,
)
```

The caller then stores the record in its own durable project checkpoint. The caller obtains any required end-frame digest from the existing secure `video_continuity` extraction/save routine. Whether an edge needs it comes from the canonical shot's explicit continuity policy; for required edges the prior and next segment records must agree on the exact digest. Once every segment has passed and adjacent continuity evidence is present, `evaluate_merge_gate(...)` issues a deterministic merge permit. After the existing merge process finishes, the caller supplies its exact ordered input list and output hash, plus a separate post-merge QA record, to `evaluate_delivery_gate(...)`.

The quality record stores the private evidence directory reference so later gate evaluation can re-open every frame and re-hash its bytes. If files disappear, become symlinks, exceed the frame size limit, or change after review, record verification fails. The gates do not merge files or create a release. They only validate evidence and issue a permit/certificate object. Persisting records, invoking FFmpeg, and routing the gates into the active worker are separate integration work.

## Validation

```sh
python -m unittest video_architecture.tests.test_quality_delivery -v
```

Tests use synthetic hashes and fake QA results only. No video provider, vision model, FFmpeg, or production worker is called.
