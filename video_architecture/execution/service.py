"""Provider-neutral execution coordinator with injected transport only."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Any
from .contracts import GenerationRequest, ExecutionError
from .adapters import AdapterRegistry, SubmissionOutcomeUnknown, AdapterError
from .queue import ExecutionQueue, QueueError
from .planner import build_generation_requests

class TransportHTTPError(RuntimeError):
    def __init__(self, status_code: int, message: str = "provider_http_error", retry_after_seconds: int | None=None):
        super().__init__(message); self.status_code=int(status_code); self.retry_after_seconds=retry_after_seconds

@dataclass
class ExecutionService:
    queue: ExecutionQueue
    adapters: AdapterRegistry

    def enqueue(self, request: GenerationRequest | dict, owner_token: str, now: float | None=None) -> dict:
        return self.queue.enqueue(request,owner_token,now)

    def enqueue_project(self, project: dict, model_id: str, owner_token: str,
                        workflow_kind: str="short_video", shot_options: dict | None=None,
                        frame_profile: dict | None=None, now: float | None=None) -> list[dict]:
        requests=build_generation_requests(project,model_id,workflow_kind,shot_options,frame_profile)
        return self.queue.enqueue_many(requests,owner_token,now)

    def submit(self, ticket: dict, token: str, transport: Callable[..., Any], now: float | None=None) -> dict:
        if not isinstance(token,str) or not token:
            raise ExecutionError("missing_runtime_provider_token")
        if not callable(transport): raise ExecutionError("transport_must_be_injected")
        task_id=str(ticket.get("task_id") or ""); claim=str(ticket.get("claim_token") or "")
        if not task_id or not claim: raise QueueError("invalid_claim")
        row=self.queue.get(task_id)
        request=GenerationRequest.from_dict(row["request"])
        try:
            adapter=self.adapters.for_model(request.model_id)
            spec=adapter.build_create_spec(request)
        except Exception as exc:
            return self.queue.mark_failed_before_submit(task_id,claim,str(exc),now)
        self.queue.mark_submitting(task_id,claim,now)
        try:
            response=transport(spec.method,spec.url,token,spec.payload)
        except TransportHTTPError as exc:
            if exc.status_code==429:
                delay=exc.retry_after_seconds if exc.retry_after_seconds is not None else 60
                return self.queue.mark_rejected(task_id,claim,"provider_http_429_rejected",delay,now=now)
            if 400<=exc.status_code<500:
                return self.queue.mark_rejected(task_id,claim,"provider_http_4xx_rejected:"+str(exc.status_code),None,now=now)
            return self.queue.mark_needs_review(task_id,claim,"provider_http_5xx_acceptance_ambiguous:"+str(exc.status_code),now)
        except Exception as exc:
            # A timeout/reset can happen after provider acceptance. Do not retry blindly.
            return self.queue.mark_needs_review(task_id,claim,"transport_outcome_unknown:"+type(exc).__name__,now)
        try:
            if not isinstance(response,tuple) or len(response)<2:
                raise SubmissionOutcomeUnknown("transport_returned_invalid_response")
            status,payload=response[0],response[1]
            if status==429:
                retry_after=response[2] if len(response)>2 and isinstance(response[2],int) else 60
                return self.queue.mark_rejected(task_id,claim,"provider_http_429_rejected",retry_after,now=now)
            if isinstance(status,int) and 400<=status<500:
                return self.queue.mark_rejected(task_id,claim,"provider_http_4xx_rejected:"+str(status),None,now=now)
            if not isinstance(status,int) or status<200 or status>=300:
                return self.queue.mark_needs_review(task_id,claim,"provider_acceptance_unknown",now)
            video_id=adapter.parse_create_response(status,payload)
        except SubmissionOutcomeUnknown as exc:
            return self.queue.mark_needs_review(task_id,claim,str(exc),now)
        except AdapterError as exc:
            return self.queue.mark_needs_review(task_id,claim,"provider_response_unconfirmed:"+str(exc),now)
        return self.queue.mark_submitted(task_id,claim,video_id,now)

    def _poll_ticket(self, ticket: dict, token: str, transport: Callable[..., Any], now: float | None=None) -> dict:
        task_id=ticket["task_id"]; video_id=ticket.get("provider_video_id")
        request=GenerationRequest.from_dict(ticket["request"])
        adapter=self.adapters.for_model(request.model_id)
        spec=adapter.build_status_spec(video_id)
        attempts=int(ticket.get("poll_attempts",0)); delay=min(10*(2**min(attempts,3)),60)
        try: response=transport(spec.method,spec.url,token,None)
        except Exception as exc:
            return self.queue.record_poll(task_id,ticket["poll_claim_token"],
                error="transport_error:"+type(exc).__name__,now=now,next_delay_seconds=delay)
        if not isinstance(response,tuple) or len(response)<2:
            return self.queue.record_poll(task_id,ticket["poll_claim_token"],
                error="invalid_transport_response",now=now,next_delay_seconds=delay)
        status,payload=response[0],response[1]
        if not isinstance(status,int) or status<200 or status>=300:
            return self.queue.record_poll(task_id,ticket["poll_claim_token"],
                error="provider_status_http_error",now=now,next_delay_seconds=delay)
        try: safe=adapter.sanitize_status(payload)
        except AdapterError:
            return self.queue.record_poll(task_id,ticket["poll_claim_token"],
                error="invalid_provider_status",now=now,next_delay_seconds=delay)
        normalized=str(safe.get("status") or "").lower()
        terminal="succeeded" if normalized in ("succeeded","success","completed","complete") else (
            "failed" if normalized in ("failed","failure","error","cancelled") else None)
        return self.queue.record_poll(task_id,ticket["poll_claim_token"],safe,terminal=terminal,
            now=now,next_delay_seconds=delay)

    def poll(self, task_id: str, token: str, transport: Callable[..., Any], now: float | None=None) -> dict:
        if not isinstance(token,str) or not token: raise ExecutionError("missing_runtime_provider_token")
        ticket=self.queue.claim_poll(task_id,now)
        return self._poll_ticket(ticket,token,transport,now)

    def poll_next(self, token: str, transport: Callable[..., Any], now: float | None=None) -> dict | None:
        if not isinstance(token,str) or not token: raise ExecutionError("missing_runtime_provider_token")
        ticket=self.queue.claim_next_poll(now)
        if ticket is None: return None
        return self._poll_ticket(ticket,token,transport,now)
