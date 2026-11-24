"""P6 cross-genre, duration, model and shadow delivery regression matrix."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from video_architecture.registry import get_model_capability
from video_architecture.rules.engine import RuleEngine
from video_architecture.execution.planner import build_generation_requests
from video_architecture.execution.contracts import ExecutionError
from video_architecture.execution.adapters import AdapterError, AdapterRegistry
from video_architecture.execution import ExecutionQueue, ExecutionService
from video_architecture.quality import (
    adapt_legacy_quality_result, evaluate_delivery_gate, evaluate_merge_gate,
)

ROOT = Path(__file__).resolve().parents[1]
MATRIX = json.loads((ROOT / "fixtures" / "regression_matrix.json").read_text())
CASES = {row["case_id"]: row for row in MATRIX["cases"]}
ENGINE = RuleEngine()
ADAPTERS = AdapterRegistry.with_agnes_models()
REQUIRED_CHECKS = (
    "action_completion", "camera_motion", "composition",
    "continuity", "visual_artifacts", "closing_state",
)


def sha(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def build_project(case: dict) -> dict:
    shots = []
    for index, (duration, beat_count) in enumerate(zip(
            case["shot_durations_seconds"], case["beat_counts"]), 1):
        beats = []
        for beat_index in range(1, beat_count + 1):
            beat = {
                "id": f"beat_{index:03d}_{beat_index:02d}",
                "order": beat_index - 1,
                "action": f"Visible action {index}-{beat_index}",
            }
            if case.get("legacy_timed_beats"):
                windows = ((0, 2), (2, 7), (7, 10))
                beat["start_seconds"], beat["end_seconds"] = windows[beat_index - 1]
            beats.append(beat)
        continuity_required = (index > 1 and
            bool(case["continuity_required_edges"][index - 2]))
        shots.append({
            "id": f"shot_{index:03d}",
            "order": index - 1,
            "duration_seconds": duration,
            "visual_prompt": f"{case['genre']} scene {index}, visually coherent original content",
            "beats": beats,
            "entity_refs": [],
            "asset_refs": [],
            "continuity": {"required_from_previous": continuity_required},
        })
    return {
        "schema_version": 1,
        "project_id": f"project_{case['case_id']}",
        "title": f"Regression fixture: {case['case_id']}",
        "genre": case["genre"],
        "duration_seconds": case["duration_seconds"],
        "sequences": [{
            "id": "sequence_001", "order": 0,
            "duration_seconds": case["duration_seconds"],
            "scenes": [{"id": "scene_001", "order": 0, "shots": shots}],
        }],
        "entities": [], "assets": [],
        "provenance": {"created_by": "p6_regression_matrix",
                       "created_at": "2026-11-20T00:00:00Z",
                       "source_brief": f"Offline {case['genre']} fixture"},
    }


def create_quality_record(project_id: str, entity_id: str, artifact_hash: str,
                          evidence_dir: Path, prefix: str,
                          previous_segment_id: str | None = None,
                          continuity_required: bool = False,
                          artifact_end_frame_hash: str | None = None,
                          previous_frame_hash: str | None = None) -> dict:
    sample_times = [0.1, 1.0, 2.0]
    frames = []
    frame_rows = []
    for index, timestamp in enumerate(sample_times, 1):
        content = f"{prefix}-frame-{index}".encode("utf-8")
        digest = sha(content)
        file_name = f"{prefix}-frame-{index}.jpg"
        path = evidence_dir / file_name
        path.write_bytes(content)
        path.chmod(0o600)
        frames.append({"time_seconds": timestamp, "sha256": digest,
                       "file_name": file_name, "pass_index": 1})
        frame_rows.append({"time_seconds": timestamp, "sha256": digest})
    manifest = {"video_sha256": artifact_hash, "sample_times": sample_times,
                "frame_sha256": frame_rows, "duration_seconds": 2.2}
    if previous_frame_hash:
        manifest["previous_segment_end_frame_sha256"] = previous_frame_hash
    raw = {
        "status": "pass", "checks": {key: "pass" for key in REQUIRED_CHECKS},
        "issues": [], "evidence_manifest": manifest,
        "evidence_frames": frames, "evidence_coverage_ok": True,
        "human_review_required": False, "delivery_blocked": False,
        "review_passes": 1, "model": "mock-p6-vision",
    }
    return adapt_legacy_quality_result(
        project_id, entity_id, artifact_hash, raw,
        entity_kind="project" if entity_id == project_id else "segment",
        previous_segment_id=previous_segment_id,
        continuity_required=continuity_required,
        artifact_end_frame_sha256=artifact_end_frame_hash,
        previous_end_frame_sha256=previous_frame_hash,
        evidence_dir=str(evidence_dir),
    )


class UniversalRegressionMatrixTests(unittest.TestCase):
    def test_every_genre_and_duration_passes_universal_structure_rules(self):
        self.assertGreaterEqual(len(CASES), 8)
        self.assertGreaterEqual(len({row["genre"] for row in MATRIX["cases"]}), 8)
        for case_id, case in CASES.items():
            with self.subTest(case=case_id):
                project = build_project(case)
                result = ENGINE.evaluate(project, "universal_video_v1")
                self.assertEqual(result["status"], "pass", result["issues"])
                self.assertEqual(result["error_count"], 0)

    def test_fixture_duration_and_shot_dimensions_are_consistent(self):
        ids = [row["case_id"] for row in MATRIX["cases"]]
        self.assertEqual(len(ids), len(set(ids)))
        for case_id, case in CASES.items():
            self.assertEqual(len(case["shot_durations_seconds"]), len(case["beat_counts"]), case_id)
            self.assertEqual(len(case["continuity_required_edges"]), len(case["shot_durations_seconds"]) - 1, case_id)
            self.assertTrue(all(isinstance(x, bool) for x in case["continuity_required_edges"]), case_id)
            self.assertEqual(sum(case["shot_durations_seconds"]), case["duration_seconds"], case_id)
            self.assertTrue(all(isinstance(x, (int, float)) and x > 0
                                for x in case["shot_durations_seconds"]), case_id)
            self.assertTrue(all(isinstance(x, int) and x >= 0 for x in case["beat_counts"]), case_id)

    def test_universal_profile_does_not_encode_genre_or_global_duration_limits(self):
        project = build_project(CASES["long_documentary_240s"])
        self.assertEqual(ENGINE.evaluate(project, "universal_video_v1")["status"], "pass")
        configured = ENGINE.rule_sets["universal_video_v1"]["rules"]
        rule_ids = {row["rule_id"] for row in configured}
        self.assertNotIn("workflow.duration_allowed", rule_ids)
        self.assertNotIn("workflow.fixed_shot_duration", rule_ids)
        self.assertNotIn("workflow.fixed_beat_count", rule_ids)

    def test_supported_model_workflows_build_adapter_specs_for_matrix(self):
        selected = (
            "narrative_drama_30s", "documentary_45s", "abstract_film_18s",
            "music_video_24s", "product_demo_8s", "long_documentary_240s",
        )
        for case_id in selected:
            case = CASES[case_id]
            with self.subTest(case=case_id):
                project = build_project(case)
                requests = build_generation_requests(
                    project, case["model_id"], case["workflow_kind"])
                self.assertEqual(len(requests), len(case["shot_durations_seconds"]))
                adapter = ADAPTERS.for_model(case["model_id"])
                specs = [adapter.build_create_spec(request) for request in requests]
                self.assertTrue(all(spec.method == "POST" for spec in specs))
                self.assertTrue(all(spec.url.endswith("/v1/videos") for spec in specs))
                if case["model_id"] == "agnes-video-v2.0":
                    self.assertTrue(all(spec.payload["num_frames"] == 81 for spec in specs))
                    self.assertTrue(all("seconds" not in spec.payload for spec in specs))
                elif case["model_id"] == "agnes-video-2.5-flash":
                    self.assertTrue(all(spec.payload["size"] == "720P" for spec in specs))
                else:
                    self.assertTrue(all(spec.payload["size"] == "1080P" for spec in specs))

    def test_model_capability_mismatch_fails_without_silent_segment_splitting(self):
        irregular = build_project(CASES["irregular_segments_18s"])
        with self.assertRaisesRegex(ExecutionError, "shot_duration_outside_model_capability"):
            build_generation_requests(irregular, "agnes-video-2.5", "long_video_segment")
        micro = build_project(CASES["micro_montage_5s"])
        requests = build_generation_requests(micro, "agnes-video-2.5-flash", "short_video")
        with self.assertRaisesRegex(AdapterError, "duration_outside_model_observed_range"):
            ADAPTERS.for_model("agnes-video-2.5-flash").build_create_spec(requests[0])

    def test_v20_is_rejected_for_long_video_and_accepted_for_short_video(self):
        project = build_project(CASES["narrative_drama_30s"])
        with self.assertRaisesRegex(ExecutionError, "workflow_not_supported_by_model"):
            build_generation_requests(project, "agnes-video-v2.0", "long_video_segment")
        short_project = build_project(CASES["product_demo_8s"])
        requests = build_generation_requests(short_project, "agnes-video-v2.0", "short_video")
        spec = ADAPTERS.for_model("agnes-video-v2.0").build_create_spec(requests[0])
        self.assertEqual(spec.payload["model"], "agnes-video-v2.0")

    def test_legacy_30_second_profile_remains_explicit_and_model_scoped(self):
        case = CASES["narrative_drama_30s"]
        project = build_project(case)
        capability = get_model_capability(case["model_id"])
        context = {"model_capability": capability,
                   "segment_durations_seconds": case["shot_durations_seconds"]}
        result = ENGINE.evaluate(project, "agnes_long_video_legacy_v1", context=context)
        self.assertEqual(result["status"], "pass", result["issues"])
        non_legacy_case = CASES["documentary_45s"]
        non_legacy = build_project(non_legacy_case)
        non_legacy_context = {"model_capability": get_model_capability(non_legacy_case["model_id"]),
                              "segment_durations_seconds": non_legacy_case["shot_durations_seconds"]}
        rejected = ENGINE.evaluate(non_legacy, "agnes_long_video_legacy_v1", context=non_legacy_context)
        self.assertEqual(rejected["status"], "blocked")

    def test_shadow_pipeline_reaches_merge_permit_and_delivery_certificate(self):
        case = CASES["music_video_24s"]
        project = build_project(case)
        project_id = project["project_id"]
        self.assertEqual(ENGINE.evaluate(project, "universal_video_v1")["status"], "pass")
        requests = build_generation_requests(project, case["model_id"], case["workflow_kind"])
        adapter = ADAPTERS.for_model(case["model_id"])
        specs = [adapter.build_create_spec(request) for request in requests]
        self.assertEqual(len(specs), len(requests))  # request translation only; no submit transport
        with tempfile.TemporaryDirectory(prefix="p6-shadow-pipeline-") as tmp:
            queue = ExecutionQueue(Path(tmp) / "execution" / "queue.json")
            service = ExecutionService(queue, ADAPTERS)
            owner_token = "p6-test-owner"
            queued = service.enqueue_project(project, case["model_id"], owner_token,
                                             workflow_kind=case["workflow_kind"], now=1000)
            self.assertEqual(len(queued), len(requests))
            transport_calls = []
            def fake_transport(method, url, token, payload):
                self.assertEqual(token, "fake-provider-token")
                transport_calls.append(method)
                if method == "POST":
                    return 200, {"video_id": f"fake_video_{len(transport_calls)}"}
                return 200, {"status": "succeeded", "progress": 100}
            for index in range(len(requests)):
                ticket = queue.claim_next(now=1001 + index)
                self.assertIsNotNone(ticket)
                outcome = service.submit(ticket, "fake-provider-token", fake_transport,
                                         now=1001 + index)
                self.assertEqual(outcome["state"], "submitted")
            for _ in range(len(requests)):
                polled = service.poll_next("fake-provider-token", fake_transport, now=1100)
                self.assertIsNotNone(polled)
                self.assertEqual(polled["state"], "succeeded")
            self.assertIsNone(service.poll_next("fake-provider-token", fake_transport, now=1100))
            self.assertEqual(transport_calls.count("POST"), len(requests))
            self.assertEqual(transport_calls.count("GET"), len(requests))
            self.assertTrue(all(row["state"] == "succeeded" for row in queue.list_tasks(owner_token)))

            evidence_dir = Path(tmp) / "evidence"
            evidence_dir.mkdir(mode=0o700)
            evidence_dir.chmod(0o700)
            records = {}
            previous_id = None
            previous_frame_hash = None
            edge_policies = case["continuity_required_edges"]
            for index, request in enumerate(requests):
                artifact_hash = sha(f"fake-video-bytes:{request.segment_id}")
                continuity_required = index > 0 and edge_policies[index - 1]
                next_edge_requires_frame = index < len(requests) - 1 and edge_policies[index]
                current_end_frame_hash = (sha(f"end-frame:{request.segment_id}")
                                          if next_edge_requires_frame else None)
                record = create_quality_record(
                    project_id, request.segment_id, artifact_hash, evidence_dir,
                    f"{request.segment_id}", previous_id,
                    continuity_required=continuity_required,
                    artifact_end_frame_hash=current_end_frame_hash,
                    previous_frame_hash=previous_frame_hash if continuity_required else None)
                records[request.segment_id] = record
                previous_id = request.segment_id
                previous_frame_hash = current_end_frame_hash
            expected_ids = [request.segment_id for request in requests]
            merge_gate = evaluate_merge_gate(project_id, expected_ids, records)
            self.assertTrue(merge_gate["allowed"], merge_gate["reasons"])
            self.assertTrue(records["shot_002"]["continuity"]["required"])
            self.assertFalse(records["shot_003"]["continuity"]["required"])
            self.assertIsNone(records["shot_002"]["artifact"]["end_frame_sha256"])
            input_rows = [{"segment_id": item["segment_id"],
                           "artifact_sha256": item["artifact_sha256"]}
                          for item in merge_gate["permit"]["segment_artifacts"]]
            merged_hash = sha("fake-merged-video-bytes")
            merge_result = {"status": "succeeded", "project_id": project_id,
                            "input_segments": input_rows,
                            "output": {"artifact_id": "fake_merged_artifact",
                                       "sha256": merged_hash}}
            final = create_quality_record(project_id, project_id, merged_hash,
                                          evidence_dir, "final_full_video")
            delivered = evaluate_delivery_gate(project_id, expected_ids, records,
                                               merge_result, final)
            self.assertTrue(delivered["ready"], delivered["reasons"])
            self.assertEqual(delivered["certificate"]["segment_ids"], expected_ids)


if __name__ == "__main__":
    unittest.main()
