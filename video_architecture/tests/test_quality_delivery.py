"""P5 evidence QA, segment continuity, merge and final delivery gate tests."""
import atexit
import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from video_architecture.quality import (
    QualityProtocolError, adapt_legacy_quality_result,
    evaluate_delivery_gate, evaluate_merge_gate,
    evaluate_segment_submission_gate, verify_quality_record,
)


def sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


_EVIDENCE_ROOT = Path(tempfile.mkdtemp(prefix="p5-quality-evidence-"))
atexit.register(shutil.rmtree, _EVIDENCE_ROOT, ignore_errors=True)


def adapt_result(project_id, entity_id, artifact_sha256, raw, **kwargs):
    for name, content in raw.get("_test_evidence_bytes", {}).items():
        target = _EVIDENCE_ROOT / name
        target.write_bytes(content)
        target.chmod(0o600)
    return adapt_legacy_quality_result(project_id, entity_id, artifact_sha256,
                                       raw, evidence_dir=str(_EVIDENCE_ROOT), **kwargs)


def qa_result(video_hash, prefix="pass1", previous_hash=None, *, status="pass",
              checks_override=None, save_frames=True, first_pass=False):
    times = [0.1, 1.0, 2.0]
    def manifest(tag, pass_index):
        hashes = [sha(f"{tag}-frame-{i}") for i in range(3)]
        item = {
            "video_sha256": video_hash,
            "sample_times": times,
            "frame_sha256": [
                {"time_seconds": ts, "sha256": digest}
                for ts, digest in zip(times, hashes)
            ],
            "duration_seconds": 2.2,
        }
        if previous_hash:
            item["previous_segment_end_frame_sha256"] = previous_hash
        frames = [
            {"time_seconds": ts, "sha256": digest,
             "file_name": f"{tag}-frame-{i}.jpg", "pass_index": pass_index}
            for i, (ts, digest) in enumerate(zip(times, hashes), 1)
        ]
        contents = {f"{tag}-frame-{i}.jpg": f"{tag}-frame-{i-1}".encode("utf-8")
                    for i in range(1, 4)}
        return item, frames, contents

    current, current_frames, current_bytes = manifest(prefix, 2 if first_pass else 1)
    frames = list(current_frames)
    evidence_bytes = dict(current_bytes)
    first_manifest = None
    if first_pass:
        first_manifest, first_frames, first_bytes = manifest("first-pass", 1)
        frames = first_frames + current_frames
        evidence_bytes.update(first_bytes)
    checks = {key: "pass" for key in (
        "action_completion", "camera_motion", "composition",
        "continuity", "visual_artifacts", "closing_state")}
    if checks_override:
        checks.update(checks_override)
    result = {
        "status": status,
        "checks": checks,
        "summary": "verified",
        "issues": [],
        "sample_times": times,
        "evidence_manifest": current,
        "evidence_frames": frames if save_frames else [],
        "evidence_coverage_ok": True,
        "human_review_required": status != "pass",
        "delivery_blocked": status != "pass",
        "model": "mock-vision",
        "review_passes": 2 if first_pass else 1,
        "_test_evidence_bytes": evidence_bytes,
    }
    if first_manifest:
        result["first_pass_evidence_manifest"] = first_manifest
    return result


def segment_record(segment_id, previous_id=None, *, status="pass", save_frames=True,
                   previous_hash=None, continuity_required=None, end_frame_hash="__auto__",
                   checks_override=None, first_pass=False):
    video_hash = sha("video-" + segment_id)
    raw = qa_result(video_hash, prefix="p-" + segment_id,
                    previous_hash=previous_hash, status=status,
                    save_frames=save_frames, first_pass=first_pass,
                    checks_override=checks_override)
    if end_frame_hash == "__auto__":
        end_frame_hash = sha("end-frame:" + segment_id)
    return adapt_result(
        "project_1", segment_id, video_hash, raw,
        previous_segment_id=previous_id,
        continuity_required=continuity_required,
        artifact_end_frame_sha256=end_frame_hash,
        previous_end_frame_sha256=previous_hash)


class QualityContractTests(unittest.TestCase):
    def test_clean_single_pass_becomes_verified_stable_record(self):
        record = segment_record("shot_a")
        self.assertEqual(record["status"], "pass")
        self.assertTrue(record["evidence"]["coverage_ok"])
        self.assertTrue(verify_quality_record(record, project_id="project_1",
                                              entity_kind="segment", entity_id="shot_a"))

    def test_missing_persisted_evidence_downgrades_pass_to_uncertain(self):
        record = segment_record("shot_a", save_frames=False)
        self.assertEqual(record["status"], "uncertain")
        self.assertIn(record["evidence"]["error"],
                      ("persisted_evidence_frames_missing", "persisted_evidence_pass_count_mismatch"))

    def test_artifact_hash_must_match_manifest(self):
        raw = qa_result(sha("different-video"))
        record = adapt_result("project_1", "shot_a", sha("actual-video"), raw,
                              artifact_end_frame_sha256=sha("end-frame:shot_a"))
        self.assertEqual(record["status"], "uncertain")
        self.assertEqual(record["evidence"]["error"], "artifact_evidence_hash_mismatch")

    def test_non_pass_check_cannot_be_hidden_by_top_level_pass(self):
        record = segment_record("shot_a", checks_override={"composition": "review"})
        self.assertEqual(record["status"], "uncertain")

    def test_missing_core_check_cannot_be_hidden_by_top_level_pass(self):
        raw = qa_result(sha("missing-check-video"))
        raw["checks"].pop("visual_artifacts")
        record = adapt_result("project_1", "shot_missing_check", sha("missing-check-video"), raw)
        self.assertEqual(record["status"], "uncertain")
        self.assertEqual(record["checks"]["visual_artifacts"], "uncertain")

    def test_non_first_segment_requires_previous_frame_and_continuity_pass(self):
        record = segment_record("shot_b", "shot_a", previous_hash=None)
        self.assertEqual(record["status"], "uncertain")
        self.assertIsNone(record["continuity"]["previous_end_frame_sha256"])

    def test_second_review_pass_keeps_both_persisted_evidence_passes(self):
        record = segment_record("shot_a", first_pass=True)
        self.assertEqual(record["status"], "pass")
        self.assertEqual(len(record["evidence"]["persisted_frames"]), 6)

    def test_identical_frame_at_same_timestamp_is_counted_separately_per_pass(self):
        video_hash = sha("identical-two-pass-video")
        raw = qa_result(video_hash, first_pass=True)
        first_manifest = raw["first_pass_evidence_manifest"]
        current_manifest = raw["evidence_manifest"]
        current_manifest["sample_times"] = list(first_manifest["sample_times"])
        current_manifest["frame_sha256"] = [dict(x) for x in first_manifest["frame_sha256"]]
        evidence_bytes = raw["_test_evidence_bytes"]
        first_by_time = {row["time_seconds"]: row for row in raw["evidence_frames"] if row["pass_index"] == 1}
        for row in raw["evidence_frames"]:
            if row["pass_index"] == 2:
                source = first_by_time[row["time_seconds"]]
                row["sha256"] = source["sha256"]
                evidence_bytes[row["file_name"]] = evidence_bytes[source["file_name"]]
        record = adapt_result("project_1", "shot_identical_pass_frame", video_hash, raw,
                              artifact_end_frame_sha256=sha("end-identical"))
        self.assertEqual(record["status"], "pass")
        persisted = record["evidence"]["persisted_frames"]
        self.assertEqual(len(persisted), 6)
        self.assertEqual(len({(x["time_seconds"], x["sha256"]) for x in persisted}), 3)
        self.assertEqual({x["pass_index"] for x in persisted}, {1, 2})

    def test_issue_identity_uses_stable_entity_reference_not_array_index(self):
        video_hash = sha("video")
        raw = qa_result(video_hash)
        raw["issues"] = [{"check": "action_completion", "severity": "major",
                           "observation": "动作未发生", "evidence_times": [1.0],
                           "repairability": "uncertain"}]
        a = adapt_result("project_1", "stable_shot", video_hash, raw,
                         artifact_end_frame_sha256=sha("end-frame:stable_shot"))
        raw["issues"] = list(reversed(raw["issues"]))
        b = adapt_result("project_1", "stable_shot", video_hash, raw,
                         artifact_end_frame_sha256=sha("end-frame:stable_shot"))
        self.assertEqual(a["issues"][0]["issue_id"], b["issues"][0]["issue_id"])
        self.assertEqual(a["issues"][0]["field_path"], "segment:stable_shot.action_completion")

    def test_tampered_record_fails_hash_verification(self):
        record = segment_record("shot_tamper")
        record["checks"]["composition"] = "fail"
        self.assertFalse(verify_quality_record(record))

    def test_changed_persisted_frame_bytes_fail_reverification(self):
        record = segment_record("shot_frame_tamper")
        self.assertTrue(verify_quality_record(record))
        frame_path = _EVIDENCE_ROOT / "p-shot_frame_tamper-frame-1.jpg"
        frame_path.write_bytes(b"changed-pixels")
        self.assertFalse(verify_quality_record(record))

    def test_boundary_hash_must_match_the_actual_predecessor_reference(self):
        video_hash = sha("boundary-check-video")
        reported_hash = sha("reported-boundary")
        actual_hash = sha("actual-predecessor-end-frame")
        raw = qa_result(video_hash, previous_hash=reported_hash)
        record = adapt_result(
            "project_1", "shot_boundary", video_hash, raw,
            previous_segment_id="shot_previous",
            artifact_end_frame_sha256=sha("shot-boundary-end"),
            previous_end_frame_sha256=actual_hash,
        )
        self.assertEqual(record["status"], "uncertain")
        self.assertFalse(record["continuity"]["boundary_hash_matches_predecessor"])

    def test_required_continuity_edge_needs_predecessor_end_frame_hash(self):
        previous = segment_record("shot_without_end_frame", end_frame_hash=None)
        boundary_hash = sha("claimed-but-unbound-end-frame")
        current = segment_record("shot_next", "shot_without_end_frame",
                                 previous_hash=boundary_hash)
        gate = evaluate_merge_gate("project_1", ["shot_without_end_frame", "shot_next"],
                                   {"shot_without_end_frame": previous, "shot_next": current})
        self.assertEqual(previous["status"], "pass")
        self.assertEqual(current["status"], "pass")
        self.assertFalse(gate["allowed"])

    def test_merge_blocks_missing_transition_policy(self):
        previous = segment_record("shot_policy_a")
        following = segment_record("shot_policy_b")
        result = evaluate_merge_gate("project_1", ["shot_policy_a", "shot_policy_b"],
                                     {"shot_policy_a": previous, "shot_policy_b": following})
        self.assertFalse(result["allowed"])
        self.assertIn("adjacent_continuity_policy_missing",
                      [x["reason"] for x in result["reasons"]])

    def test_explicit_hard_cut_does_not_need_end_frame_chain(self):
        previous = segment_record("shot_hardcut_a", end_frame_hash=None)
        current = segment_record("shot_hardcut_b", "shot_hardcut_a",
                                 continuity_required=False, end_frame_hash=None)
        result = evaluate_merge_gate("project_1", ["shot_hardcut_a", "shot_hardcut_b"],
                                     {"shot_hardcut_a": previous, "shot_hardcut_b": current})
        self.assertEqual(previous["status"], "pass")
        self.assertEqual(current["status"], "pass")
        self.assertTrue(result["allowed"], result["reasons"])

    def test_invalid_identifiers_fail_closed(self):
        with self.assertRaises(QualityProtocolError):
            adapt_result("project_1", "shots[0]", sha("v"), qa_result(sha("v")),
                         artifact_end_frame_sha256=sha("end-frame:v"))


class DeliveryGateTests(unittest.TestCase):
    def setUp(self):
        self.a_end_hash = sha("shot-a-end-frame")
        self.a = segment_record("shot_a", end_frame_hash=self.a_end_hash)
        self.b = segment_record("shot_b", "shot_a", previous_hash=self.a_end_hash)
        self.records = {"shot_a": self.a, "shot_b": self.b}
        self.ids = ["shot_a", "shot_b"]

    def test_first_segment_can_start_without_prior_qa(self):
        result = evaluate_segment_submission_gate("project_1", self.ids, {}, "shot_a")
        self.assertTrue(result["allowed"])

    def test_next_segment_requires_prior_verified_pass(self):
        blocked = evaluate_segment_submission_gate("project_1", self.ids, {}, "shot_b")
        allowed = evaluate_segment_submission_gate("project_1", self.ids, self.records, "shot_b")
        self.assertFalse(blocked["allowed"])
        self.assertTrue(allowed["allowed"])

    def test_submission_gate_requires_predecessor_end_frame_only_when_edge_requires_it(self):
        previous_without_end = segment_record("shot_a_no_end", end_frame_hash=None)
        records = {"shot_a_no_end": previous_without_end}
        hard_cut = evaluate_segment_submission_gate(
            "project_1", ["shot_a_no_end", "shot_b_cut"], records, "shot_b_cut",
            continuity_required=False)
        continuous = evaluate_segment_submission_gate(
            "project_1", ["shot_a_no_end", "shot_b_cont"], records, "shot_b_cont",
            continuity_required=True)
        self.assertTrue(hard_cut["allowed"])
        self.assertFalse(continuous["allowed"])
        self.assertEqual(continuous["reason"], "predecessor_end_frame_required_for_continuity")

    def test_all_segments_and_continuity_issue_merge_permit(self):
        result = evaluate_merge_gate("project_1", self.ids, self.records)
        self.assertTrue(result["allowed"])
        self.assertEqual(result["permit"]["segment_ids"], self.ids)
        self.assertEqual(len(result["permit"]["segment_artifacts"]), 2)

    def test_merge_blocked_when_one_segment_is_uncertain(self):
        bad = segment_record("shot_b", "shot_a", previous_hash=self.a_end_hash, status="uncertain")
        result = evaluate_merge_gate("project_1", self.ids, {"shot_a": self.a, "shot_b": bad})
        self.assertFalse(result["allowed"])

    def test_merge_blocked_when_continuity_frame_is_missing(self):
        bad = segment_record("shot_b", "shot_a")
        result = evaluate_merge_gate("project_1", self.ids, {"shot_a": self.a, "shot_b": bad})
        self.assertFalse(result["allowed"])
        self.assertIn("adjacent_segment_continuity_unverified",
                      [x["reason"] for x in result["reasons"]])

    def test_merge_rejects_boundary_hash_not_equal_to_previous_artifact_end_frame(self):
        unrelated = segment_record("shot_b", "shot_a", previous_hash=sha("unrelated-end-frame"))
        result = evaluate_merge_gate("project_1", self.ids,
                                     {"shot_a": self.a, "shot_b": unrelated})
        self.assertFalse(result["allowed"])
        self.assertIn("adjacent_segment_continuity_unverified",
                      [x["reason"] for x in result["reasons"]])

    def test_merge_reports_missing_quality_record_separately_from_missing_edge_policy(self):
        previous = segment_record("shot_missing_a")
        result = evaluate_merge_gate("project_1", ["shot_missing_a", "shot_missing_b"],
                                     {"shot_missing_a": previous})
        self.assertFalse(result["allowed"])
        reasons = [row["reason"] for row in result["reasons"]]
        self.assertIn("missing_or_tampered_quality_record", reasons)
        self.assertNotIn("adjacent_continuity_policy_missing", reasons)

    def test_duplicate_or_missing_expected_ids_block_merge(self):
        duplicate = evaluate_merge_gate("project_1", ["shot_a", "shot_a"], self.records)
        missing = evaluate_merge_gate("project_1", ["shot_a", "shot_c"], self.records)
        self.assertFalse(duplicate["allowed"])
        self.assertFalse(missing["allowed"])

    def test_release_requires_exact_ordered_inputs_and_final_qa(self):
        gate = evaluate_merge_gate("project_1", self.ids, self.records)
        permit_rows = gate["permit"]["segment_artifacts"]
        inputs = [{"segment_id": x["segment_id"], "artifact_sha256": x["artifact_sha256"]}
                  for x in permit_rows]
        merged_hash = sha("merged-movie")
        merge_result = {"status": "succeeded", "project_id": "project_1",
                        "input_segments": inputs,
                        "output": {"artifact_id": "merged_1", "sha256": merged_hash}}
        final_raw = qa_result(merged_hash, prefix="final")
        final = adapt_result("project_1", "project_1", merged_hash,
                             final_raw, entity_kind="project")
        result = evaluate_delivery_gate("project_1", self.ids, self.records,
                                        merge_result, final)
        self.assertTrue(result["ready"])
        self.assertEqual(result["decision"], "release_ready")
        self.assertTrue(result["certificate"]["certificate_sha256"])

    def test_release_blocked_when_merge_input_order_changes(self):
        gate = evaluate_merge_gate("project_1", self.ids, self.records)
        inputs = [{"segment_id": x["segment_id"], "artifact_sha256": x["artifact_sha256"]}
                  for x in reversed(gate["permit"]["segment_artifacts"])]
        merged_hash = sha("merged-movie")
        merge_result = {"status": "succeeded", "project_id": "project_1",
                        "input_segments": inputs,
                        "output": {"artifact_id": "merged_1", "sha256": merged_hash}}
        final = adapt_result(
            "project_1", "project_1", merged_hash,
            qa_result(merged_hash, prefix="final"), entity_kind="project")
        result = evaluate_delivery_gate("project_1", self.ids, self.records,
                                        merge_result, final)
        self.assertFalse(result["ready"])
        self.assertIn("merge_input_order_or_hash_mismatch", result["reasons"])

    def test_release_blocked_when_post_merge_review_does_not_match_output(self):
        gate = evaluate_merge_gate("project_1", self.ids, self.records)
        inputs = [{"segment_id": x["segment_id"], "artifact_sha256": x["artifact_sha256"]}
                  for x in gate["permit"]["segment_artifacts"]]
        merged_hash = sha("merged-movie")
        merge_result = {"status": "succeeded", "project_id": "project_1",
                        "input_segments": inputs,
                        "output": {"artifact_id": "merged_1", "sha256": merged_hash}}
        final = adapt_result(
            "project_1", "project_1", sha("wrong-video"),
            qa_result(sha("wrong-video"), prefix="final"), entity_kind="project")
        result = evaluate_delivery_gate("project_1", self.ids, self.records,
                                        merge_result, final)
        self.assertFalse(result["ready"])
        self.assertIn("final_quality_artifact_hash_mismatch", result["reasons"])


if __name__ == "__main__":
    unittest.main()
