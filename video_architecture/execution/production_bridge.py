"""Gated parent-outbox to P4 queue production bridge; no import-time IO."""
from __future__ import annotations
import copy, hashlib, hmac, threading, time
from pathlib import Path
from urllib.parse import urlparse
from . import AdapterRegistry, ExecutionQueue, ExecutionService
from .bridge import build_request, reconcile_enqueue


class ProductionBridge:
    def __init__(self, *, data_dir, web_secret, config_getter, token_getter,
                 jobs_lock, jobs_load, jobs_save, job_record, call_transport,
                 transport_error_factory, allowed_download_hosts,
                 create_interval_seconds, scheduler_state_load, scheduler_state_save,
                 create_lock):
        self.data_dir = Path(data_dir)
        self.web_secret = str(web_secret or "").encode("utf-8")
        self.config_getter, self.token_getter = config_getter, token_getter
        self.jobs_lock, self.jobs_load, self.jobs_save = jobs_lock, jobs_load, jobs_save
        self.job_record, self.call_transport = job_record, call_transport
        self.transport_error_factory = transport_error_factory
        self.allowed_download_hosts = set(allowed_download_hosts)
        self.create_interval_seconds = create_interval_seconds
        self.scheduler_state_load, self.scheduler_state_save = scheduler_state_load, scheduler_state_save
        self.create_lock = create_lock
        self._runtime_lock = threading.Lock(); self._worker_lock = threading.Lock()
        self._queue = None; self._service = None

    def canary_enabled(self):
        return self.config_getter().get("video_p4_canary_enabled") is True

    def update_config_exclusively(self, callback):
        """Serialize a canary-switch write with any in-flight create/poll cycle.

        Disabling the global switch waits for an already-running provider call to
        finish, then prevents the next create attempt before returning to caller.
        """
        with self._worker_lock:
            return callback()

    def owner_token(self, parent_id):
        if not self.web_secret: return ""
        return hmac.new(self.web_secret, ("agnes-video-p4-owner:" + str(parent_id)).encode(), hashlib.sha256).hexdigest()

    @property
    def queue_path(self):
        return self.data_dir / "video_execution_v2" / "queue.json"

    def runtime(self, create=False):
        if not create and not self.queue_path.exists(): return None, None
        with self._runtime_lock:
            if self._queue is None:
                self._queue = ExecutionQueue(self.queue_path)
                self._service = ExecutionService(self._queue, AdapterRegistry.with_agnes_models())
            return self._queue, self._service

    def recover(self):
        if self.queue_path.is_file() and not self.queue_path.is_symlink():
            queue, _ = self.runtime(False)
            if queue is not None: return queue.recover_interrupted()
        return {"requeued_claims": 0, "needs_review": 0}

    def _persist_enqueued_ids(self, parent_id, reconciled_parent):
        with self.jobs_lock:
            jobs = self.jobs_load(); latest = jobs.get(parent_id)
            if not isinstance(latest, dict): return False
            lexec = latest.get("execution_v2") or {}; nexec = reconciled_parent.get("execution_v2") or {}
            if lexec.get("engine") != "p4" or nexec.get("engine") != "p4": return False
            lrows = (lexec.get("outbox") or {}).get("entries") or []
            nrows = (nexec.get("outbox") or {}).get("entries") or []
            by_request = {r.get("request_id"): r for r in nrows if isinstance(r, dict)}
            changed = False
            for row in lrows:
                if not isinstance(row, dict) or row.get("queue_task_id"): continue
                candidate = by_request.get(row.get("request_id"))
                if (not isinstance(candidate, dict) or not candidate.get("queue_task_id")
                        or candidate.get("request_fingerprint") != row.get("request_fingerprint")
                        or candidate.get("segment_id") != row.get("segment_id")):
                    continue
                for key in ("queue_task_id", "state", "deduplicated"):
                    row[key] = candidate.get(key)
                row["updated_at"] = int(time.time()); changed = True
            if changed:
                latest["updated_at"] = int(time.time()); jobs[parent_id] = latest; self.jobs_save(jobs)
            return True

    def _apply_queue_snapshot(self, parent_id, task_rows):
        with self.jobs_lock:
            jobs = self.jobs_load(); parent = jobs.get(parent_id)
            if not isinstance(parent, dict) or (parent.get("execution_v2") or {}).get("engine") != "p4": return False
            entries = (parent.get("execution_v2") or {}).get("outbox", {}).get("entries") or []
            segments = parent.get("segments") or []; changed = False
            for entry in entries:
                if not isinstance(entry, dict): continue
                task = task_rows.get(entry.get("queue_task_id")) if entry.get("queue_task_id") else None
                if not isinstance(task, dict): continue
                state = task.get("state")
                provider = task.get("provider_status") if isinstance(task.get("provider_status"), dict) else {}
                provider_state = str(provider.get("status") or "").lower()
                provider_id = task.get("provider_video_id")
                segment = next((r for r in segments if isinstance(r, dict) and r.get("index") == entry.get("segment_index")), None)
                if segment is None: continue
                if entry.get("state") != state:
                    entry["state"] = state; entry["updated_at"] = int(time.time()); changed = True
                error = str(task.get("last_error") or "")[:240]
                if error and entry.get("last_error") != error: entry["last_error"] = error; changed = True
                if provider_id and segment.get("video_id") != provider_id: segment["video_id"] = provider_id; changed = True
                if segment.get("p4_task_id") != task.get("task_id"): segment["p4_task_id"] = task.get("task_id"); changed = True
                if state in ("queued", "retry_wait"): seg_state = "pending_creation"
                elif state in ("claimed", "submitting"): seg_state = "creating"
                elif state in ("submitted", "polling"): seg_state = "processing" if provider_state in ("processing", "in_progress", "running") else "queued"
                elif state in ("succeeded", "failed", "needs_review", "cancelled"): seg_state = state
                else: seg_state = "needs_review"
                if segment.get("status") != seg_state: segment["status"] = seg_state; changed = True
                progress = provider.get("progress")
                if isinstance(progress, (int, float)) and not isinstance(progress, bool): progress = max(0, min(100, int(progress)))
                elif state == "succeeded": progress = 100
                if progress is not None and segment.get("progress") != progress: segment["progress"] = progress; changed = True
                source_url = provider.get("url")
                if isinstance(source_url, str) and source_url.startswith("https://"):
                    parsed_url = urlparse(source_url)
                    if (len(source_url) <= 4096 and parsed_url.scheme == "https"
                            and parsed_url.hostname in self.allowed_download_hosts
                            and not parsed_url.username and not parsed_url.password):
                        if segment.get("url") != source_url or segment.get("video_url") != source_url:
                            segment["url"] = source_url; segment["video_url"] = source_url; changed = True
                    elif state == "succeeded":
                        segment["status"] = "needs_review"; segment["error"] = "P4 status URL host is not in the approved media allowlist"; changed = True
                if state in ("failed", "needs_review") and error and segment.get("error") != error:
                    segment["error"] = error; changed = True
                elif state not in ("failed", "needs_review") and segment.get("error"):
                    segment["error"] = None; changed = True
                if state == "succeeded" and not segment.get("url"):
                    segment["status"] = "needs_review"; segment["error"] = "Provider completed but did not return an allowlisted video URL"; changed = True
                if provider_id:
                    child = jobs.get(provider_id)
                    if not isinstance(child, dict):
                        child = self.job_record(provider_id, parent.get("model"), parent.get("prompt", ""), None,
                            provider_id, None, {"target_seconds": parent.get("total_seconds"), "segment_index": entry.get("segment_index"),
                            "segment_seconds": parent.get("segment_seconds"), "parent_id": parent_id})
                    child.update({k: segment.get(k) for k in ("status", "progress", "url", "video_url", "error") if k in segment})
                    jobs[provider_id] = child
            states = [r.get("status") for r in segments if isinstance(r, dict)]
            if states and all(s == "succeeded" for s in states): parent_state = "succeeded"
            elif "needs_review" in states: parent_state = "needs_review"
            elif "failed" in states: parent_state = "failed"
            elif states and all(s == "cancelled" for s in states): parent_state = "cancelled"
            elif any(s in ("creating", "queued", "processing") for s in states): parent_state = "processing"
            else: parent_state = parent.get("status", "queued")
            parent_progress = int(100 * sum(s == "succeeded" for s in states) / max(1, len(states)))
            if parent.get("status") != parent_state or parent.get("progress") != parent_progress:
                parent["status"] = parent_state; parent["progress"] = parent_progress; changed = True
            if changed:
                parent["updated_at"] = int(time.time()); jobs[parent_id] = parent; self.jobs_save(jobs)
            return changed

    def reconcile_parent(self, parent_id, allow_enqueue=False):
        with self.jobs_lock:
            parent = copy.deepcopy(self.jobs_load().get(parent_id))
        if not isinstance(parent, dict) or (parent.get("execution_v2") or {}).get("engine") != "p4": return False
        execution = parent.get("execution_v2") or {}
        owner = self.owner_token(parent_id)
        if allow_enqueue and self.canary_enabled() and execution.get("provider_submission_approved") is True:
            if not owner: return False
            queue, _ = self.runtime(create=True)
            reconciled, rows = reconcile_enqueue(parent, queue, owner, now=time.time())
            if rows: self._persist_enqueued_ids(parent_id, reconciled)
        queue, _ = self.runtime(create=False)
        if queue is None: return False
        # Recover the narrow dual-write crash window: queue append succeeded but
        # jobs.json did not yet receive queue_task_id. Search only this project's
        # owner namespace and require both local idempotency key and request hash.
        with self.jobs_lock: latest = copy.deepcopy(self.jobs_load().get(parent_id))
        if not isinstance(latest, dict): return False
        latest_exec = latest.get("execution_v2") or {}
        latest_entries = (latest_exec.get("outbox") or {}).get("entries") or []
        if owner and any(isinstance(row, dict) and not row.get("queue_task_id") for row in latest_entries):
            existing = queue.list_tasks(owner)
            by_key = {row.get("idempotency_key"): row for row in existing}
            linked_parent = copy.deepcopy(latest)
            linked = False
            for entry in (linked_parent.get("execution_v2") or {}).get("outbox", {}).get("entries") or []:
                if not isinstance(entry, dict) or entry.get("queue_task_id"):
                    continue
                try:
                    request = build_request(linked_parent, entry)
                    candidate = by_key.get(request.idempotency_key())
                except Exception:
                    candidate = None
                if (isinstance(candidate, dict)
                        and candidate.get("request_fingerprint") == request.fingerprint()):
                    entry["queue_task_id"] = candidate["task_id"]
                    entry["state"] = candidate.get("state")
                    entry["deduplicated"] = True
                    linked = True
            if linked:
                self._persist_enqueued_ids(parent_id, linked_parent)
                with self.jobs_lock: latest = copy.deepcopy(self.jobs_load().get(parent_id))
                if not isinstance(latest, dict): return False
        task_rows = {}
        execution = latest.get("execution_v2") or {}
        approval_active = (execution.get("provider_submission_approved") is True
                           and execution.get("canary_closed") is not True)
        may_create = approval_active and self.canary_enabled()
        for entry in (execution.get("outbox") or {}).get("entries") or []:
            task_id = entry.get("queue_task_id") if isinstance(entry, dict) else None
            if task_id:
                try:
                    task = queue.get(task_id)
                    if (not approval_active and task.get("state") in ("queued", "retry_wait", "claimed")):
                        # Per-project approval revoke and worker claim serialize on the queue lock.
                        # The global switch alone pauses (but does not cancel) queued work.
                        queue.cancel(task_id, owner)
                        task = queue.get(task_id)
                    task_rows[task_id] = task
                except Exception:
                    pass
        return self._apply_queue_snapshot(parent_id, task_rows)

    def _transport(self, method, url, token, payload):
        try: return self.call_transport(method, url, token, payload)
        except Exception as exc:
            converted = self.transport_error_factory(exc)
            if converted is not None: raise converted from None
            raise

    def once(self, now=None):
        now = time.time() if now is None else float(now)
        if not self._worker_lock.acquire(False): return False
        try:
            with self.jobs_lock:
                jobs = self.jobs_load()
                projects = {jid: copy.deepcopy(p) for jid, p in jobs.items() if isinstance(p, dict)
                            and (p.get("execution_v2") or {}).get("engine") == "p4"}
            if not projects and not self.queue_path.exists(): return False
            approved = any((p.get("execution_v2") or {}).get("provider_submission_approved") is True for p in projects.values())
            queue, service = self.runtime(create=(self.canary_enabled() and approved))
            if queue is None: return False
            for jid, parent in projects.items():
                approved = (parent.get("execution_v2") or {}).get("provider_submission_approved") is True
                self.reconcile_parent(jid, allow_enqueue=(self.canary_enabled() and approved))
            with self.jobs_lock:
                jobs = self.jobs_load()
                projects = {jid: copy.deepcopy(p) for jid, p in jobs.items() if isinstance(p, dict)
                            and (p.get("execution_v2") or {}).get("engine") == "p4"}
            token = self.token_getter()
            if token:
                # Poll accepted work even after the create kill-switch is turned off.
                for jid, parent in projects.items():
                    entries = (parent.get("execution_v2") or {}).get("outbox", {}).get("entries") or []
                    for entry in entries:
                        task_id = entry.get("queue_task_id") if isinstance(entry, dict) else None
                        if not task_id: continue
                        try: row = queue.get(task_id)
                        except Exception: continue
                        if row.get("state") in ("submitted", "polling") and float(row.get("next_poll_at") or 0) <= now:
                            try: service.poll(task_id, token, self._transport, now=now)
                            except Exception: pass
                            self.reconcile_parent(jid, allow_enqueue=False)
                            return True
            if not self.canary_enabled() or not token: return False
            # Share the exact create mutex with the legacy scheduler; a common
            # persisted throttle timestamp alone cannot prevent concurrent sends.
            if not self.create_lock.acquire(False): return False
            try:
                scheduler = self.scheduler_state_load()
                last = float(scheduler.get("last_create_attempt_at") or 0)
                if now < last + self.create_interval_seconds(): return False
                for jid, parent in projects.items():
                    if (parent.get("execution_v2") or {}).get("provider_submission_approved") is not True: continue
                    entries = (parent.get("execution_v2") or {}).get("outbox", {}).get("entries") or []
                    for entry in entries:
                        task_id = entry.get("queue_task_id") if isinstance(entry, dict) else None
                        if not task_id: continue
                        try: row = queue.get(task_id)
                        except Exception: continue
                        if row.get("state") not in ("queued", "retry_wait") or float(row.get("next_attempt_at") or 0) > now: continue
                        with self.jobs_lock: latest = self.jobs_load().get(jid) or {}
                        if ((latest.get("execution_v2") or {}).get("provider_submission_approved") is not True
                                or not self.canary_enabled()): continue
                        ticket = queue.claim_task(task_id, now=now)
                        if ticket is None: continue
                        scheduler["last_create_attempt_at"] = now
                        try:
                            self.scheduler_state_save(scheduler)
                        except Exception:
                            # A local throttle persistence failure occurs before
                            # the provider boundary. Fail this claimed item closed.
                            try:
                                queue.mark_failed_before_submit(
                                    task_id, ticket["claim_token"],
                                    "local_scheduler_state_persist_failed", now=now)
                            except Exception:
                                pass
                            self.reconcile_parent(jid, allow_enqueue=False)
                            return True
                        try: service.submit(ticket, token, self._transport, now=now)
                        except Exception: pass
                        self.reconcile_parent(jid, allow_enqueue=False)
                        return True
                return False
            finally:
                self.create_lock.release()
        finally:
            self._worker_lock.release()
