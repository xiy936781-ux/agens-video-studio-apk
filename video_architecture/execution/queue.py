"""Small durable execution queue with conservative exactly-once safeguards.

The queue guarantees local idempotent enqueue. It does not claim provider-side
exactly-once delivery. An interrupted in-flight submit becomes needs_review.
"""
from __future__ import annotations
import copy, hashlib, hmac, json, os, threading, time, uuid
from pathlib import Path
from typing import Any
from .contracts import GenerationRequest, ExecutionError

class QueueError(ValueError): pass

_LOCK_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}
_TERMINAL = {"succeeded", "failed", "cancelled"}
_STATES = {"queued", "claimed", "submitting", "submitted", "polling", "retry_wait", "needs_review", "succeeded", "failed", "cancelled"}
_VIDEO_ID_RE = __import__("re").compile(r"^[A-Za-z0-9._ -]{1,256}$")


def _lock_for(path: Path):
    key = str(path.resolve())
    with _LOCK_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _owner(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise QueueError("missing_owner")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

class ExecutionQueue:
    def __init__(self, storage_path: str | os.PathLike[str], max_tasks: int = 10000):
        self.path = Path(storage_path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.parent.is_symlink(): raise QueueError("unsafe_queue_directory")
        os.chmod(self.path.parent, 0o700)
        if self.path.is_symlink() or (self.path.exists() and not self.path.is_file()):
            raise QueueError("unsafe_queue_file")
        self.max_tasks = max(1, int(max_tasks))
        self._lock = _lock_for(self.path)

    def _read(self) -> dict:
        if not self.path.exists(): return {"schema_version":1,"tasks":{}}
        if self.path.is_symlink() or not self.path.is_file() or self.path.stat().st_size > 64*1024*1024:
            raise QueueError("unsafe_queue_file")
        try: data=json.loads(self.path.read_text(encoding="utf-8"))
        except Exception: raise QueueError("invalid_queue_file") from None
        if not isinstance(data,dict) or data.get("schema_version")!=1 or not isinstance(data.get("tasks"),dict):
            raise QueueError("invalid_queue_schema")
        return data

    def _write(self, data: dict) -> None:
        payload=(json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n").encode("utf-8")
        if len(payload)>64*1024*1024: raise QueueError("queue_file_too_large")
        tmp=self.path.parent/("."+self.path.name+"."+uuid.uuid4().hex+".tmp")
        fd=None
        try:
            fd=os.open(str(tmp),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            os.fchmod(fd,0o600)
            with os.fdopen(fd,"wb",closefd=True) as stream:
                fd=None; stream.write(payload); stream.flush(); os.fsync(stream.fileno())
            os.replace(tmp,self.path); os.chmod(self.path,0o600)
        finally:
            if fd is not None: os.close(fd)
            try: tmp.unlink(missing_ok=True)
            except Exception: pass

    @staticmethod
    def _public(row: dict, include_claim: bool=False, include_poll_claim: bool=False) -> dict:
        result=copy.deepcopy(row)
        result.pop("owner_hash",None)
        if not include_claim: result.pop("claim_token",None)
        if not include_poll_claim: result.pop("poll_claim_token",None)
        return result

    def enqueue(self, request: GenerationRequest | dict, owner_token: str, now: float | None=None) -> dict:
        rows=self.enqueue_many([request],owner_token,now)
        return rows[0]

    def enqueue_many(self, requests: list[GenerationRequest | dict], owner_token: str,
                     now: float | None=None) -> list[dict]:
        """Atomically enqueue a project batch; no partial queue on capacity/conflict."""
        owner_hash=_owner(owner_token)
        if not isinstance(requests,list) or not requests:
            raise QueueError("requests_must_be_nonempty_list")
        timestamp=float(time.time() if now is None else now)
        prepared=[]; batch_keys={}
        for item in requests:
            if isinstance(item,dict): item=GenerationRequest.from_dict(item)
            elif not isinstance(item,GenerationRequest): raise QueueError("invalid_generation_request")
            item.validate(); request_data=item.to_dict()
            fingerprint=item.fingerprint(); key=item.idempotency_key()
            previous=batch_keys.get(key)
            if previous is not None:
                if previous!=fingerprint: raise QueueError("idempotency_conflict")
                raise QueueError("duplicate_idempotency_key_in_batch")
            batch_keys[key]=fingerprint
            prepared.append((key,fingerprint,request_data))
        with self._lock:
            data=self._read(); tasks=data["tasks"]
            existing_by_key={row.get("idempotency_key"):row for row in tasks.values()
                             if row.get("owner_hash")==owner_hash}
            result=[]; new_rows=[]
            for key,fingerprint,request_data in prepared:
                existing=existing_by_key.get(key)
                if existing:
                    if existing.get("request_fingerprint")!=fingerprint:
                        raise QueueError("idempotency_conflict")
                    value=self._public(existing); value["deduplicated"]=True
                    result.append(value); continue
                task_id=uuid.uuid4().hex
                row={"task_id":task_id,"owner_hash":owner_hash,"idempotency_key":key,
                     "request_fingerprint":fingerprint,"request":request_data,"state":"queued",
                     "created_at":timestamp,"updated_at":timestamp,"attempts":0,
                     "next_attempt_at":timestamp,"claim_token":None,"claim_expires_at":None,
                     "poll_claim_token":None,"poll_claim_expires_at":None,"poll_attempts":0,"next_poll_at":None,
                     "submit_started_at":None,"provider_video_id":None,"provider_status":None,
                     "last_error":None,"retry_after":None}
                new_rows.append(row)
                value=self._public(row); value["deduplicated"]=False
                result.append(value)
            if len(tasks)+len(new_rows)>self.max_tasks: raise QueueError("queue_full")
            for row in new_rows: tasks[row["task_id"]]=row
            if new_rows: self._write(data)
            return result

    def get(self, task_id: str, owner_token: str | None=None) -> dict:
        with self._lock:
            row=self._read()["tasks"].get(task_id)
            if not row: raise QueueError("task_not_found")
            if owner_token is not None and not hmac.compare_digest(row.get("owner_hash",""),_owner(owner_token)):
                raise QueueError("task_not_found")
            return self._public(row)

    def claim_next(self, now: float | None=None, lease_seconds: int=60) -> dict | None:
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); tasks=data["tasks"]
            candidates=[x for x in tasks.values() if x.get("state") in ("queued","retry_wait") and float(x.get("next_attempt_at") or 0)<=timestamp]
            if not candidates: return None
            row=min(candidates,key=lambda x:(float(x.get("next_attempt_at") or 0),float(x.get("created_at") or 0),x["task_id"]))
            row["state"]="claimed"; row["claim_token"]=uuid.uuid4().hex
            row["claim_expires_at"]=timestamp+max(1,int(lease_seconds)); row["updated_at"]=timestamp
            self._write(data); return self._public(row,include_claim=True)

    def claim_task(self, task_id: str, now: float | None=None, lease_seconds: int=60) -> dict | None:
        """Claim one explicitly selected outbox task without claiming other projects."""
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); row=data["tasks"].get(str(task_id))
            if not row or row.get("state") not in ("queued","retry_wait"):
                return None
            if float(row.get("next_attempt_at") or 0)>timestamp:
                return None
            row["state"]="claimed"; row["claim_token"]=uuid.uuid4().hex
            row["claim_expires_at"]=timestamp+max(1,int(lease_seconds)); row["updated_at"]=timestamp
            self._write(data); return self._public(row,include_claim=True)

    def _mutate_claim(self, task_id: str, claim_token: str, allowed: set[str], now: float | None, mutate):
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or not hmac.compare_digest(str(row.get("claim_token") or ""),str(claim_token or "")):
                raise QueueError("invalid_claim")
            if row.get("state") not in allowed: raise QueueError("invalid_state_transition")
            if row.get("state")=="claimed" and float(row.get("claim_expires_at") or 0)<=timestamp:
                raise QueueError("claim_expired")
            mutate(row,timestamp); row["updated_at"]=timestamp
            self._write(data); return self._public(row)

    def mark_submitting(self, task_id: str, claim_token: str, now: float | None=None) -> dict:
        def apply(row,t):
            row["state"]="submitting"; row["attempts"]=int(row.get("attempts",0))+1
            row["submit_started_at"]=t; row["claim_expires_at"]=None; row["last_error"]=None
        return self._mutate_claim(task_id,claim_token,{"claimed"},now,apply)

    def mark_submitted(self, task_id: str, claim_token: str, video_id: str, now: float | None=None) -> dict:
        if not isinstance(video_id,str) or not video_id.strip() or not _VIDEO_ID_RE.fullmatch(video_id): raise QueueError("invalid_provider_video_id")
        def apply(row,t):
            existing=row.get("provider_video_id")
            if existing and existing!=video_id: raise QueueError("provider_video_id_conflict")
            row.update({"state":"submitted","provider_video_id":video_id,"submitted_at":t,
                        "next_poll_at":t+10,"claim_token":None,"claim_expires_at":None,"last_error":None})
        return self._mutate_claim(task_id,claim_token,{"submitting"},now,apply)

    def mark_needs_review(self, task_id: str, claim_token: str, reason: str, now: float | None=None) -> dict:
        def apply(row,t):
            row.update({"state":"needs_review","last_error":str(reason)[:500],"claim_token":None,
                        "claim_expires_at":None,"review_required_at":t})
        return self._mutate_claim(task_id,claim_token,{"submitting"},now,apply)

    def mark_rejected(self, task_id: str, claim_token: str, reason: str, retry_after_seconds: int | None=None,
                      max_attempts: int=4, now: float | None=None) -> dict:
        def apply(row,t):
            row["last_error"]=str(reason)[:500]; row["claim_token"]=None; row["claim_expires_at"]=None
            if retry_after_seconds is not None and int(row.get("attempts",0))<max_attempts:
                delay=max(1,min(86400,int(retry_after_seconds)))
                row["state"]="retry_wait"; row["next_attempt_at"]=t+delay; row["retry_after"]=delay
            else:
                row["state"]="failed"; row["failed_at"]=t
        return self._mutate_claim(task_id,claim_token,{"submitting"},now,apply)

    def mark_failed_before_submit(self, task_id: str, claim_token: str, reason: str, now: float | None=None) -> dict:
        def apply(row,t):
            row.update({"state":"failed","last_error":str(reason)[:500],"failed_at":t,
                        "claim_token":None,"claim_expires_at":None})
        return self._mutate_claim(task_id,claim_token,{"claimed"},now,apply)

    def claim_poll(self, task_id: str, now: float | None=None, lease_seconds: int=30) -> dict:
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or not row.get("provider_video_id"): raise QueueError("task_not_found")
            if row.get("state") not in ("submitted","polling"): raise QueueError("task_not_pollable")
            if float(row.get("next_poll_at") or 0)>timestamp: raise QueueError("poll_not_due")
            if row.get("poll_claim_token") and float(row.get("poll_claim_expires_at") or 0)>timestamp:
                raise QueueError("poll_already_claimed")
            row["state"]="polling"; row["poll_claim_token"]=uuid.uuid4().hex
            row["poll_claim_expires_at"]=timestamp+max(1,int(lease_seconds)); row["updated_at"]=timestamp
            self._write(data); return self._public(row,include_poll_claim=True)

    def claim_next_poll(self, now: float | None=None, lease_seconds: int=30) -> dict | None:
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); tasks=data["tasks"]
            candidates=[row for row in tasks.values()
                if row.get("state") in ("submitted","polling") and row.get("provider_video_id")
                and float(row.get("next_poll_at") or 0)<=timestamp
                and (not row.get("poll_claim_token") or float(row.get("poll_claim_expires_at") or 0)<=timestamp)]
            if not candidates: return None
            row=min(candidates,key=lambda x:(float(x.get("next_poll_at") or 0),float(x.get("submitted_at") or 0),x["task_id"]))
            row["state"]="polling"; row["poll_claim_token"]=uuid.uuid4().hex
            row["poll_claim_expires_at"]=timestamp+max(1,int(lease_seconds)); row["updated_at"]=timestamp
            self._write(data); return self._public(row,include_poll_claim=True)

    def record_poll(self, task_id: str, poll_claim_token: str, provider_status: dict | None=None,
                    terminal: str | None=None, error: str | None=None,
                    now: float | None=None, next_delay_seconds: int | None=None) -> dict:
        timestamp=float(time.time() if now is None else now)
        if terminal not in (None,"succeeded","failed"): raise QueueError("invalid_poll_terminal_state")
        delay=max(1,min(3600,int(next_delay_seconds if next_delay_seconds is not None else 10)))
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or not hmac.compare_digest(str(row.get("poll_claim_token") or ""),str(poll_claim_token or "")):
                raise QueueError("invalid_poll_claim")
            if float(row.get("poll_claim_expires_at") or 0)<=timestamp:
                raise QueueError("poll_claim_expired")
            if row.get("state")!="polling": raise QueueError("invalid_state_transition")
            row["poll_attempts"]=int(row.get("poll_attempts",0))+1
            row["poll_claim_token"]=None; row["poll_claim_expires_at"]=None
            if provider_status is not None: row["provider_status"]=copy.deepcopy(provider_status)
            if error:
                row["last_poll_error"]=str(error)[:240]
                row["next_poll_at"]=timestamp+delay
                row["state"]="polling"
            elif terminal:
                row["state"]=terminal; row["finished_at"]=timestamp
                row["next_poll_at"]=None; row["last_error"]=str((provider_status or {}).get("message") or "")[:500] if terminal=="failed" else None
                row.pop("last_poll_error",None)
            else:
                row["state"]="polling"; row["next_poll_at"]=timestamp+delay
                row.pop("last_poll_error",None)
            row["updated_at"]=timestamp
            self._write(data); return self._public(row)

    def mark_polling(self, task_id: str, video_id: str, now: float | None=None) -> dict:
        timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or row.get("provider_video_id")!=video_id: raise QueueError("task_not_found")
            if row.get("state") not in ("submitted","polling"): raise QueueError("invalid_state_transition")
            row["state"]="polling"; row["last_polled_at"]=timestamp; row["updated_at"]=timestamp
            self._write(data); return self._public(row)

    def finish(self, task_id: str, video_id: str, succeeded: bool, provider_status: dict | None=None,
               error: str | None=None, now: float | None=None) -> dict:
        timestamp=float(time.time() if now is None else now)
        state="succeeded" if succeeded else "failed"
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or row.get("provider_video_id")!=video_id: raise QueueError("task_not_found")
            if row.get("state") not in ("submitted","polling"): raise QueueError("invalid_state_transition")
            row.update({"state":state,"provider_status":copy.deepcopy(provider_status or {}),
                        "last_error":str(error)[:500] if error else None,"finished_at":timestamp,"updated_at":timestamp,
                        "next_poll_at":None,"poll_claim_token":None,"poll_claim_expires_at":None})
            self._write(data); return self._public(row)

    def recover_interrupted(self, now: float | None=None) -> dict:
        timestamp=float(time.time() if now is None else now); result={"requeued_claims":0,"needs_review":0}
        with self._lock:
            data=self._read(); changed=False
            for row in data["tasks"].values():
                if row.get("state")=="claimed" and float(row.get("claim_expires_at") or 0)<=timestamp:
                    row.update({"state":"queued","claim_token":None,"claim_expires_at":None,"next_attempt_at":timestamp,"updated_at":timestamp})
                    result["requeued_claims"]+=1; changed=True
                elif row.get("state")=="submitting":
                    row.update({"state":"needs_review","last_error":"process_interrupted_during_provider_submit; provider acceptance is unknown",
                                "claim_token":None,"claim_expires_at":None,"review_required_at":timestamp,"updated_at":timestamp})
                    result["needs_review"]+=1; changed=True
            if changed: self._write(data)
        return result

    def resolve_needs_review(self, task_id: str, owner_token: str, *,
                             provider_video_id: str | None=None,
                             confirmed_not_created: bool=False,
                             now: float | None=None) -> dict:
        """Resolve an ambiguous submit only with an explicit external finding."""
        owner_hash=_owner(owner_token); timestamp=float(time.time() if now is None else now)
        if bool(provider_video_id)==bool(confirmed_not_created):
            raise QueueError("provide_video_id_or_confirm_not_created")
        if provider_video_id is not None and (not isinstance(provider_video_id,str) or not provider_video_id.strip() or not _VIDEO_ID_RE.fullmatch(provider_video_id)):
            raise QueueError("invalid_provider_video_id")
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or not hmac.compare_digest(row.get("owner_hash",""),owner_hash):
                raise QueueError("task_not_found")
            if row.get("state")!="needs_review": raise QueueError("task_not_in_needs_review")
            if provider_video_id:
                row.update({"state":"submitted","provider_video_id":provider_video_id,
                            "submitted_at":timestamp,"next_poll_at":timestamp+10,
                            "last_error":None,"resolved_at":timestamp,
                            "resolution":"provider_video_id_confirmed"})
            else:
                row.update({"state":"queued","next_attempt_at":timestamp,
                            "last_error":None,"resolved_at":timestamp,
                            "resolution":"operator_confirmed_not_created"})
            row["updated_at"]=timestamp
            self._write(data); return self._public(row)

    def prune_completed(self, now: float | None=None, retention_seconds: int=604800) -> int:
        """Remove only old terminal records; retain needs_review and active work."""
        timestamp=float(time.time() if now is None else now); cutoff=timestamp-max(60,int(retention_seconds))
        removed=0
        with self._lock:
            data=self._read(); tasks=data["tasks"]
            for task_id,row in list(tasks.items()):
                if row.get("state") not in _TERMINAL: continue
                finished=float(row.get("finished_at") or row.get("failed_at") or row.get("cancelled_at") or row.get("updated_at") or 0)
                if finished<=cutoff:
                    tasks.pop(task_id,None); removed+=1
            if removed: self._write(data)
        return removed

    def cancel(self, task_id: str, owner_token: str, now: float | None=None) -> dict:
        owner_hash=_owner(owner_token); timestamp=float(time.time() if now is None else now)
        with self._lock:
            data=self._read(); row=data["tasks"].get(task_id)
            if not row or not hmac.compare_digest(row.get("owner_hash",""),owner_hash):
                raise QueueError("task_not_found")
            if row.get("state") not in ("queued","claimed","retry_wait"):
                raise QueueError("task_cannot_be_cancelled_after_submit_started")
            row.update({"state":"cancelled","claim_token":None,"claim_expires_at":None,
                        "cancelled_at":timestamp,"updated_at":timestamp})
            self._write(data); return self._public(row)

    def list_tasks(self, owner_token: str | None=None) -> list[dict]:
        owner_hash=_owner(owner_token) if owner_token is not None else None
        with self._lock:
            rows=list(self._read()["tasks"].values())
            if owner_hash: rows=[x for x in rows if hmac.compare_digest(x.get("owner_hash",""),owner_hash)]
            return [self._public(x) for x in sorted(rows,key=lambda x:(x.get("created_at",0),x["task_id"]))]
