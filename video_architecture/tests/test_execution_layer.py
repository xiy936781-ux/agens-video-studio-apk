from __future__ import annotations
import json, os, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from video_architecture.execution import (
    GenerationRequest, ExecutionError, AdapterRegistry, AdapterError,
    SubmissionOutcomeUnknown, ExecutionQueue, QueueError, ExecutionService,
    build_generation_requests,
)
from video_architecture.execution.service import TransportHTTPError


def req(model="agnes-video-2.5-flash", request_id="req_v1", segment="shot_0001", **kwargs):
    base={"request_id":request_id,"project_id":"project_demo","segment_id":segment,
          "model_id":model,"prompt":"A distinct visual scene","input_mode":"text"}
    base.update(kwargs)
    return GenerationRequest(**base)


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.registry=AdapterRegistry.with_agnes_models()

    def test_v20_translates_standard_request_to_frames_payload(self):
        adapter=self.registry.for_model("agnes-video-v2.0")
        spec=adapter.build_create_spec(req("agnes-video-v2.0"))
        self.assertEqual((spec.method,spec.url),("POST","https://apihub.agnes-ai.com/v1/videos"))
        self.assertEqual(spec.payload,{"model":"agnes-video-v2.0","prompt":"A distinct visual scene",
            "width":1152,"height":768,"num_frames":81,"frame_rate":24})
        self.assertFalse(adapter.provider_idempotency_supported)

    def test_v20_image_input_maps_to_legacy_image_field(self):
        adapter=self.registry.for_model("agnes-video-v2.0")
        spec=adapter.build_create_spec(req("agnes-video-v2.0",input_mode="image",image_uri="https://assets.example/start.jpg"))
        self.assertEqual(spec.payload["image"],"https://assets.example/start.jpg")
        self.assertNotIn("mode",spec.payload)

    def test_25_text_input_maps_seconds_size_and_mode(self):
        adapter=self.registry.for_model("agnes-video-2.5-flash")
        spec=adapter.build_create_spec(req(duration_seconds=10))
        self.assertEqual(spec.payload,{"model":"agnes-video-2.5-flash","prompt":"A distinct visual scene",
                                      "seconds":"10","size":"720P","mode":"text"})

    def test_25_keyframe_input_maps_first_frame(self):
        adapter=self.registry.for_model("agnes-video-2.5")
        spec=adapter.build_create_spec(req("agnes-video-2.5",input_mode="keyframe",duration_seconds=6.5,
            first_frame_uri="https://assets.example/frame.jpg"))
        self.assertEqual(spec.payload["seconds"],"6.5")
        self.assertEqual(spec.payload["size"],"1080P")
        self.assertEqual(spec.payload["first_frame"],"https://assets.example/frame.jpg")
        self.assertEqual(spec.payload["aspect_ratio"],"16:9")

    def test_25_character_reference_mode_respects_model_specific_limit(self):
        flash=self.registry.for_model("agnes-video-2.5-flash")
        refs=tuple(f"https://assets.example/ref{i}.jpg" for i in range(5))
        self.assertEqual(len(flash.build_create_spec(req(input_mode="reference",workflow_kind="long_video_segment",duration_seconds=10,reference_image_uris=refs)).payload["images"]),5)
        with self.assertRaisesRegex(AdapterError,"reference_image_count"):
            flash.build_create_spec(req(input_mode="reference",workflow_kind="long_video_segment",duration_seconds=10,reference_image_uris=refs+("https://assets.example/ref5.jpg",)))

    def test_unsupported_model_or_mode_or_duration_fails_closed(self):
        with self.assertRaisesRegex(AdapterError,"no_adapter_registered"):
            self.registry.for_model("not-registered")
        with self.assertRaisesRegex(AdapterError,"input_mode_not_supported"):
            self.registry.for_model("agnes-video-v2.0").build_create_spec(req("agnes-video-v2.0",input_mode="keyframe",first_frame_uri="https://assets.example/frame.jpg"))
        with self.assertRaisesRegex(AdapterError,"long_video_not_supported"):
            self.registry.for_model("agnes-video-v2.0").build_create_spec(req("agnes-video-v2.0",workflow_kind="long_video_segment"))
        with self.assertRaisesRegex(AdapterError,"duration_outside"):
            self.registry.for_model("agnes-video-2.5").build_create_spec(req("agnes-video-2.5",duration_seconds=13))

    def test_create_response_without_video_id_is_ambiguous(self):
        adapter=self.registry.for_model("agnes-video-2.5")
        with self.assertRaises(SubmissionOutcomeUnknown): adapter.parse_create_response(200,{"status":"queued"})
        self.assertEqual(adapter.parse_create_response(201,{"video_id":"vid_123"}),"vid_123")

    def test_long_segment_keyframe_mode_does_not_add_unverified_aspect_ratio_field(self):
        adapter=self.registry.for_model("agnes-video-2.5-flash")
        spec=adapter.build_create_spec(req(input_mode="keyframe",workflow_kind="long_video_segment",
            duration_seconds=10,first_frame_uri="https://assets.example/end.jpg"))
        self.assertEqual(spec.payload["first_frame"],"https://assets.example/end.jpg")
        self.assertNotIn("aspect_ratio",spec.payload)

    def test_status_parser_rejects_noncanonical_provider_video_ids(self):
        adapter=self.registry.for_model("agnes-video-2.5")
        for value in ("../bad","id?token=x","", "   ", None):
            with self.subTest(video_id=value):
                with self.assertRaises(AdapterError): adapter.build_status_spec(value)

    def test_status_url_uses_escaped_video_id_and_sanitization(self):
        adapter=self.registry.for_model("agnes-video-2.5")
        spec=adapter.build_status_spec("video id with space")
        self.assertIn("video%20id%20with%20space",spec.url)
        sanitized = adapter.sanitize_status({"status":"processing","progress":45,"url":"https://v.example/a.mp4",
                                              "secret":"do-not-copy","message":"private-token-do-not-store",
                                              "error_code":"possible-secret-text"})
        self.assertNotIn("token", sanitized)
        self.assertNotIn("message", sanitized)
        self.assertNotIn("error_code", sanitized)

    def test_request_validation_rejects_malformed_or_mismatched_inputs(self):
        with self.assertRaisesRegex(ExecutionError,"keyframe_mode_requires"):
            req(input_mode="keyframe",duration_seconds=5).validate()
        with self.assertRaisesRegex(ExecutionError,"image_uri_requires"):
            req(image_uri="https://assets.example/a.jpg").validate()
        with self.assertRaisesRegex(ExecutionError,"invalid_segment_id"):
            req(segment="../secret").validate()


class ExecutionPlannerTests(unittest.TestCase):
    def project(self):
        return {"schema_version":1,"project_id":"project_planner","title":"Planner sample","duration_seconds":10,
          "sequences":[{"id":"seq_main","duration_seconds":10,"scenes":[{"id":"scene_main","shots":[
            {"id":"shot_alpha","order":0,"duration_seconds":6,"visual_prompt":"A person opens a bright red door.","entity_refs":["person_1"],"asset_refs":[]},
            {"id":"shot_beta","order":1,"duration_seconds":4,"visual_prompt":"A view of the garden beyond."}
          ]}]}],"entities":[{"id":"person_1","type":"character","name":"Person"}],"assets":[],
          "provenance":{"created_by":"test","created_at":"2026-11-20","source_brief":"sample"}}

    def test_canonical_project_becomes_stable_model_neutral_segment_requests(self):
        first=build_generation_requests(self.project(),"agnes-video-2.5-flash","long_video_segment")
        second=build_generation_requests(self.project(),"agnes-video-2.5-flash","long_video_segment")
        self.assertEqual([x.segment_id for x in first],["shot_alpha","shot_beta"])
        self.assertEqual([x.request_id for x in first],[x.request_id for x in second])
        self.assertEqual([x.duration_seconds for x in first],[6,4])
        self.assertEqual(first[0].metadata["scene_id"],"scene_main")

    def test_v20_uses_explicit_frame_profile_instead_of_fabricating_duration(self):
        rows=build_generation_requests(self.project(),"agnes-video-v2.0","short_video")
        self.assertTrue(all(x.duration_seconds is None for x in rows))
        self.assertTrue(all(x.frame_count==81 and x.frame_rate==24 for x in rows))

    def test_input_assets_are_explicit_per_stable_shot_id(self):
        rows=build_generation_requests(self.project(),"agnes-video-2.5","short_video",{
          "shot_alpha":{"input_mode":"keyframe","first_frame_uri":"https://assets.example/keyframe.jpg"}})
        self.assertEqual(rows[0].input_mode,"keyframe")
        self.assertIsNone(rows[1].first_frame_uri)

    def test_planner_fails_closed_for_missing_prompt_or_unsupported_segment_length(self):
        project=self.project(); project["sequences"][0]["scenes"][0]["shots"][0]["visual_prompt"]=""
        with self.assertRaisesRegex(ExecutionError,"visual_prompt_required"):
            build_generation_requests(project,"agnes-video-2.5","long_video_segment")
        project=self.project(); project["sequences"][0]["scenes"][0]["shots"][0]["duration_seconds"]=13
        with self.assertRaisesRegex(ExecutionError,"outside_model_capability"):
            build_generation_requests(project,"agnes-video-2.5","long_video_segment")

    def test_planner_rejects_non_video_models_and_duplicate_segment_ids(self):
        with self.assertRaisesRegex(ExecutionError,"not_video_generation"):
            build_generation_requests(self.project(),"agnes-3.0-flash")
        project=self.project(); project["sequences"][0]["scenes"][0]["shots"][1]["id"]="shot_alpha"
        with self.assertRaisesRegex(ExecutionError,"duplicate_stable_shot_id"):
            build_generation_requests(project,"agnes-video-2.5","long_video_segment")


class ExecutionQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"private"/"queue.json"
        self.queue=ExecutionQueue(self.path)

    def test_enqueue_is_idempotent_and_owner_bound(self):
        a=self.queue.enqueue(req(),"owner-secret",now=10)
        b=self.queue.enqueue(req(),"owner-secret",now=12)
        self.assertEqual(a["task_id"],b["task_id"]); self.assertFalse(a["deduplicated"]); self.assertTrue(b["deduplicated"])
        self.assertEqual(len(self.queue.list_tasks("owner-secret")),1)
        self.assertEqual(self.queue.list_tasks("other-owner"),[])
        with self.assertRaisesRegex(QueueError,"idempotency_conflict"):
            self.queue.enqueue(req(prompt="different prompt"),"owner-secret",now=12)

    def test_claim_is_exclusive_and_transition_requires_claim_token(self):
        row=self.queue.enqueue(req(),"owner",now=0)
        ticket=self.queue.claim_next(now=1,lease_seconds=10)
        self.assertEqual(ticket["task_id"],row["task_id"])
        self.assertIsNone(self.queue.claim_next(now=1))
        with self.assertRaisesRegex(QueueError,"invalid_claim"):
            self.queue.mark_submitting(ticket["task_id"],"wrong-token",now=2)
        submitted=self.queue.mark_submitting(ticket["task_id"],ticket["claim_token"],now=2)
        self.assertEqual(submitted["state"],"submitting")
        accepted=self.queue.mark_submitted(ticket["task_id"],ticket["claim_token"],"vid_abc",now=3)
        self.assertEqual(accepted["state"],"submitted"); self.assertEqual(accepted["provider_video_id"],"vid_abc")

    def test_claim_expiry_requeues_only_before_submit_started(self):
        self.queue.enqueue(req(),"owner",now=0)
        first=self.queue.claim_next(now=1,lease_seconds=5)
        recovered=self.queue.recover_interrupted(now=7)
        self.assertEqual(recovered["requeued_claims"],1)
        next_ticket=self.queue.claim_next(now=7)
        self.assertEqual(next_ticket["task_id"],first["task_id"])

    def test_expired_claim_cannot_start_provider_submission(self):
        self.queue.enqueue(req(),"owner",now=0); ticket=self.queue.claim_next(now=1,lease_seconds=2)
        with self.assertRaisesRegex(QueueError,"claim_expired"):
            self.queue.mark_submitting(ticket["task_id"],ticket["claim_token"],now=4)

    def test_interrupted_provider_submit_goes_to_needs_review_never_auto_retries(self):
        self.queue.enqueue(req(),"owner",now=0)
        ticket=self.queue.claim_next(now=1); self.queue.mark_submitting(ticket["task_id"],ticket["claim_token"],now=2)
        recovered=self.queue.recover_interrupted(now=3)
        self.assertEqual(recovered["needs_review"],1)
        self.assertEqual(self.queue.get(ticket["task_id"])["state"],"needs_review")
        self.assertIsNone(self.queue.claim_next(now=99999))

    def test_only_confirmed_rejection_can_enter_retry_wait(self):
        self.queue.enqueue(req(),"owner",now=0); t=self.queue.claim_next(now=1)
        self.queue.mark_submitting(t["task_id"],t["claim_token"],now=2)
        retry=self.queue.mark_rejected(t["task_id"],t["claim_token"],"HTTP 429",60,now=3)
        self.assertEqual(retry["state"],"retry_wait"); self.assertEqual(retry["next_attempt_at"],63)
        self.assertIsNone(self.queue.claim_next(now=62)); self.assertIsNotNone(self.queue.claim_next(now=63))

    def test_retry_limit_turns_rejection_into_failed(self):
        self.queue.enqueue(req(),"owner",now=0); t=self.queue.claim_next(now=1)
        self.queue.mark_submitting(t["task_id"],t["claim_token"],now=2)
        self.queue.mark_rejected(t["task_id"],t["claim_token"],"HTTP 429",10,max_attempts=1,now=3)
        self.assertEqual(self.queue.get(t["task_id"])["state"],"failed")

    def test_submitted_task_can_poll_and_finish(self):
        self.queue.enqueue(req(),"owner",now=0); t=self.queue.claim_next(now=1)
        self.queue.mark_submitting(t["task_id"],t["claim_token"],now=2)
        self.queue.mark_submitted(t["task_id"],t["claim_token"],"vid_1",now=3)
        self.assertEqual(self.queue.mark_polling(t["task_id"],"vid_1",now=4)["state"],"polling")
        done=self.queue.finish(t["task_id"],"vid_1",True,{"status":"completed"},now=5)
        self.assertEqual(done["state"],"succeeded")

    def test_batch_enqueue_existing_conflict_does_not_commit_new_siblings(self):
        first=req(segment="shot_one")
        existing=self.queue.enqueue(first,"owner",now=0)
        changed=req(segment="shot_one",prompt="changed prompt")
        sibling=req(segment="shot_two")
        with self.assertRaisesRegex(QueueError,"idempotency_conflict"):
            self.queue.enqueue_many([changed,sibling],"owner",now=1)
        self.assertEqual(len(self.queue.list_tasks("owner")),1)
        self.assertEqual(self.queue.list_tasks("owner")[0]["task_id"],existing["task_id"])

    def test_batch_enqueue_is_atomic_when_queue_capacity_is_insufficient(self):
        full=ExecutionQueue(Path(self.temp.name)/"small"/"queue.json",max_tasks=1)
        requests=[req(segment="shot_one"),req(segment="shot_two")]
        with self.assertRaisesRegex(QueueError,"queue_full"):
            full.enqueue_many(requests,"owner",now=0)
        self.assertEqual(full.list_tasks("owner"),[])

    def test_concurrent_repeated_enqueue_creates_exactly_one_task(self):
        def add(_): return self.queue.enqueue(req(),"owner",now=1)
        with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(add,range(20)))
        self.assertEqual(len({x["task_id"] for x in results}),1)
        self.assertEqual(len(self.queue.list_tasks("owner")),1)
        self.assertEqual(sum(not x["deduplicated"] for x in results),1)

    def test_claim_token_is_worker_only_and_owner_cannot_cancel_submitted_task(self):
        row=self.queue.enqueue(req(),"owner",now=0); ticket=self.queue.claim_next(now=1)
        self.assertIn("claim_token",ticket)
        self.assertNotIn("claim_token",self.queue.get(row["task_id"],"owner"))
        self.queue.mark_submitting(ticket["task_id"],ticket["claim_token"],now=2)
        self.queue.mark_submitted(ticket["task_id"],ticket["claim_token"],"vid_private",now=3)
        with self.assertRaisesRegex(QueueError,"cannot_be_cancelled"):
            self.queue.cancel(ticket["task_id"],"owner",now=4)
        with self.assertRaisesRegex(QueueError,"task_not_found"):
            self.queue.get(ticket["task_id"],"wrong-owner")

    def test_ambiguous_submit_requires_explicit_resolution_before_retry_or_poll(self):
        row=self.queue.enqueue(req(),"owner",now=0); ticket=self.queue.claim_next(now=1)
        self.queue.mark_submitting(ticket["task_id"],ticket["claim_token"],now=2)
        self.queue.mark_needs_review(ticket["task_id"],ticket["claim_token"],"timeout",now=3)
        with self.assertRaisesRegex(QueueError,"provide_video_id_or_confirm"):
            self.queue.resolve_needs_review(row["task_id"],"owner",now=4)
        accepted=self.queue.resolve_needs_review(row["task_id"],"owner",provider_video_id="vid_found",now=4)
        self.assertEqual(accepted["state"],"submitted"); self.assertEqual(accepted["provider_video_id"],"vid_found")
        row2=self.queue.enqueue(req(request_id="req_v2",segment="shot_2"),"owner",now=5)
        ticket2=self.queue.claim_next(now=5); self.queue.mark_submitting(ticket2["task_id"],ticket2["claim_token"],now=6)
        self.queue.mark_needs_review(ticket2["task_id"],ticket2["claim_token"],"timeout",now=7)
        retried=self.queue.resolve_needs_review(row2["task_id"],"owner",confirmed_not_created=True,now=8)
        self.assertEqual(retried["state"],"queued")

    def test_pruning_removes_only_old_terminal_tasks_and_preserves_needs_review(self):
        success=self.queue.enqueue(req(),"owner",now=0); t=self.queue.claim_next(now=1)
        self.queue.mark_submitting(t["task_id"],t["claim_token"],now=2); self.queue.mark_submitted(t["task_id"],t["claim_token"],"vid_done",now=3)
        self.queue.finish(t["task_id"],"vid_done",True,now=4)
        uncertain=self.queue.enqueue(req(request_id="req_uncertain",segment="shot_uncertain"),"owner",now=0)
        t2=next(x for x in self.queue.list_tasks("owner") if x["task_id"]==uncertain["task_id"])
        ticket2=self.queue.claim_next(now=1); self.queue.mark_submitting(ticket2["task_id"],ticket2["claim_token"],now=2)
        self.queue.mark_needs_review(ticket2["task_id"],ticket2["claim_token"],"unknown",now=3)
        removed=self.queue.prune_completed(now=1000,retention_seconds=60)
        self.assertEqual(removed,1)
        self.assertEqual(self.queue.get(uncertain["task_id"])["state"],"needs_review")

    def test_queued_task_can_be_cancelled_before_submission(self):
        row=self.queue.enqueue(req(),"owner",now=0)
        cancelled=self.queue.cancel(row["task_id"],"owner",now=2)
        self.assertEqual(cancelled["state"],"cancelled")
        self.assertIsNone(self.queue.claim_next(now=3))

    def test_owner_secrets_are_not_written_to_queue_file(self):
        self.queue.enqueue(req(),"top-secret-owner",now=0)
        raw=self.path.read_text(encoding="utf-8")
        self.assertNotIn("top-secret-owner",raw)
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777,0o700)


class ExecutionServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.queue=ExecutionQueue(Path(self.temp.name)/"queue.json")
        self.service=ExecutionService(self.queue,AdapterRegistry.with_agnes_models())

    def claim(self,rq=None):
        self.service.enqueue(rq or req(duration_seconds=10),"owner",now=1)
        return self.queue.claim_next(now=2)

    def test_mocked_submit_succeeds_without_network_and_does_not_persist_provider_token(self):
        ticket=self.claim(); calls=[]
        def fake_transport(method,url,token,payload):
            calls.append((method,url,token,payload)); return 201,{"video_id":"vid_mock"}
        result=self.service.submit(ticket,"runtime-token-only",fake_transport,now=3)
        self.assertEqual(result["state"],"submitted"); self.assertEqual(result["provider_video_id"],"vid_mock")
        self.assertEqual(calls[0][0],"POST"); self.assertEqual(calls[0][2],"runtime-token-only")
        self.assertNotIn("runtime-token-only",Path(self.temp.name,"queue.json").read_text(encoding="utf-8"))

    def test_submit_timeout_becomes_needs_review_and_is_not_retried(self):
        ticket=self.claim()
        def timeout(*args): raise TimeoutError("simulated response loss")
        result=self.service.submit(ticket,"runtime-token",timeout,now=3)
        self.assertEqual(result["state"],"needs_review")
        self.assertIsNone(self.queue.claim_next(now=99999))

    def test_http_429_is_scheduled_for_safe_retry(self):
        ticket=self.claim()
        def limited(*args): raise TransportHTTPError(429,"rate limited",30)
        result=self.service.submit(ticket,"runtime-token",limited,now=3)
        self.assertEqual(result["state"],"retry_wait"); self.assertEqual(result["next_attempt_at"],33)

    def test_http_5xx_goes_to_review_because_acceptance_is_unknown(self):
        ticket=self.claim()
        def upstream(*args): raise TransportHTTPError(500,"gateway error")
        result=self.service.submit(ticket,"runtime-token",upstream,now=3)
        self.assertEqual(result["state"],"needs_review")

    def test_2xx_without_video_id_goes_to_review(self):
        ticket=self.claim()
        result=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"status":"queued"}),now=3)
        self.assertEqual(result["state"],"needs_review")

    def test_provider_status_polling_sanitizes_then_marks_success(self):
        ticket=self.claim(); result=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_poll"}),now=3)
        calls=[]
        def status(method,url,token,payload):
            calls.append((method,url)); return 200,{"status":"completed","progress":100,"url":"https://video.example/f.mp4","api_key":"hidden"}
        final=self.service.poll(result["task_id"],"runtime-token",status,now=13)
        self.assertEqual(final["state"],"succeeded")
        self.assertEqual(final["provider_status"],{"status":"completed","progress":100,"url":"https://video.example/f.mp4"})
        self.assertEqual(calls[0][0],"GET")

    def test_enqueue_project_is_all_or_nothing_and_idempotent_as_a_batch(self):
        project=ExecutionPlannerTests().project()
        first=self.service.enqueue_project(project,"agnes-video-2.5-flash","owner",workflow_kind="long_video_segment",now=10)
        again=self.service.enqueue_project(project,"agnes-video-2.5-flash","owner",workflow_kind="long_video_segment",now=12)
        self.assertEqual(len(first),2); self.assertTrue(all(not x["deduplicated"] for x in first))
        self.assertTrue(all(x["deduplicated"] for x in again))
        self.assertEqual(len(self.queue.list_tasks("owner")),2)
        tiny=ExecutionQueue(Path(self.temp.name)/"tiny"/"queue.json",max_tasks=1)
        service=ExecutionService(tiny,AdapterRegistry.with_agnes_models())
        with self.assertRaisesRegex(QueueError,"queue_full"):
            service.enqueue_project(project,"agnes-video-2.5-flash","owner",workflow_kind="long_video_segment",now=10)
        self.assertEqual(tiny.list_tasks("owner"),[])

    def test_failed_provider_status_marks_task_failed(self):
        ticket=self.claim(); result=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_bad"}),now=3)
        failed=self.service.poll(result["task_id"],"runtime-token",lambda *args:(200,{"status":"failed","message":"generation failed","api_key":"hidden"}),now=13)
        self.assertEqual(failed["state"],"failed")
        self.assertNotIn("api_key",failed["provider_status"])

    def test_poll_worker_claims_due_tasks_and_schedules_next_poll(self):
        ticket=self.claim(); submitted=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_schedule"}),now=3)
        self.assertIsNone(self.service.poll_next("runtime-token",lambda *args:(200,{"status":"processing"}),now=12))
        processing=self.service.poll_next("runtime-token",lambda *args:(200,{"status":"processing","progress":40}),now=13)
        self.assertEqual(processing["state"],"polling")
        self.assertEqual(processing["next_poll_at"],23)
        self.assertIsNone(self.service.poll_next("runtime-token",lambda *args:(200,{"status":"completed"}),now=22))
        completed=self.service.poll_next("runtime-token",lambda *args:(200,{"status":"completed","progress":100}),now=23)
        self.assertEqual(completed["state"],"succeeded")

    def test_poll_transport_error_uses_backoff_without_recreating_video(self):
        ticket=self.claim(); submitted=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_poll_error"}),now=3)
        failed_poll=self.service.poll(submitted["task_id"],"runtime-token",lambda *args: (_ for _ in ()).throw(TimeoutError()),now=13)
        self.assertEqual(failed_poll["state"],"polling")
        self.assertEqual(failed_poll["next_poll_at"],23)
        self.assertEqual(failed_poll["provider_video_id"],"vid_poll_error")
        self.assertIsNone(self.queue.claim_next(now=99999))

    def test_expired_poll_lease_can_be_reclaimed_but_old_result_is_rejected(self):
        ticket=self.claim(); submitted=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_poll_lease"}),now=3)
        old=self.queue.claim_poll(submitted["task_id"],now=13,lease_seconds=2)
        newer=self.queue.claim_poll(submitted["task_id"],now=16,lease_seconds=10)
        self.assertNotEqual(old["poll_claim_token"],newer["poll_claim_token"])
        with self.assertRaisesRegex(QueueError,"invalid_poll_claim"):
            self.queue.record_poll(submitted["task_id"],old["poll_claim_token"],{"status":"completed"},terminal="succeeded",now=17)

    def test_poll_claim_token_is_not_exposed_by_task_lookup(self):
        ticket=self.claim(); submitted=self.service.submit(ticket,"runtime-token",lambda *args:(200,{"video_id":"vid_claim"}),now=3)
        poll_ticket=self.queue.claim_poll(submitted["task_id"],now=13)
        self.assertIn("poll_claim_token",poll_ticket)
        self.assertNotIn("poll_claim_token",self.queue.get(submitted["task_id"]))
        with self.assertRaisesRegex(QueueError,"poll_already_claimed"):
            self.queue.claim_poll(submitted["task_id"],now=14)

    def test_missing_runtime_token_does_not_start_submit(self):
        ticket=self.claim()
        with self.assertRaisesRegex(ExecutionError,"missing_runtime_provider_token"):
            self.service.submit(ticket,"",lambda *args:None,now=3)
        self.assertEqual(self.queue.get(ticket["task_id"])["state"],"claimed")

if __name__ == "__main__": unittest.main()
