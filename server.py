#!/usr/bin/env python3
import math, stat
import http.server, json, os, hmac, hashlib, socket, urllib.request, urllib.error, threading, re, shutil, subprocess, tempfile, time, uuid, base64, copy, importlib.util, sys
from pathlib import Path
import timeline_model
import character_consistency
import character_consistency_review
import storyboard_director
import video_continuity
import video_spatial_plan
import video_boundary_qa
import director_quality_review
import director_quality_review_v2 as director_quality_review_phase3
import phase3_gate
from director_ai2_candidate import ai_director_team
import ai_director_plan_store
import ai_director_task_store
import cogvideox_backend
from video_architecture.candidates.qa_motion_conflict_guard_20261120 import shot_roi_workbench_api
from video_architecture.execution import make_outbox_entry
from video_architecture.execution.production_bridge import ProductionBridge
from video_architecture.execution.service import TransportHTTPError
from urllib.parse import urlparse, quote, parse_qs
from email.utils import parsedate_to_datetime

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("AGNES_DATA_DIR", str(ROOT / "data")))
OUT = Path(os.environ.get("AGNES_OUTPUT_DIR", str(ROOT / "outputs")))
DATA.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
CFG = DATA / "config.json"

# Website access token (separate from upstream Agnes API key).
# Read once at startup; change requires restart.
WEB_API_TOKEN = os.environ.get("AGNES_API_TOKEN", "")

# Independent short-lived playback signing secret.
# Must NOT be the same value as AGNES_API_TOKEN.  When unset, the
# signed-playback path fails closed (403) while Bearer downloads keep working.
PLAY_SECRET = os.environ.get("AGNES_PLAY_SECRET", "")

# ---- Long-video configuration ----
LONG_VIDEO_SECONDS = {30, 60}
SEGMENT_SECONDS = 10  # must be within 4–12 for agnes-video-2.5/2.5-flash
ALLOWED_DOWNLOAD_HOSTS = {"platform-outputs.agnes-ai.space"}
# CogVideoX video_result URLs are currently served from UCloud object-storage
# subdomains. Keep this provider-specific: do not widen the shared Agnes
# allowlist or let unrelated jobs download from arbitrary UCloud hosts.
COGVIDEOX_ALLOWED_DOWNLOAD_SUFFIXES = (".ufileos.com",)

# ---- Segment cache limits ----
SEGMENT_MAX_BYTES = 500 * 1024 * 1024  # 500 MB hard cap per cached file
PROXY_CACHE_MAX_BYTES = 1024 * 1024 * 1024  # 1 GB hard cap per proxied short-video cache

# Per-(jid, seg_index) download lock registry: prevents concurrent duplicate
# downloads of the same segment while allowing parallel work on other jid/idx.
_seg_cache_locks = {}
_seg_cache_locks_guard = threading.Lock()


def _is_cogvideox_job(job: dict | None) -> bool:
    if not isinstance(job, dict):
        return False
    return str(job.get("backend") or "").strip().lower() == "cogvideox-flash" or str(job.get("model") or "").strip().lower() == "cogvideox-flash"


def _is_allowed_video_source(url: str, *, job: dict | None = None,
                             provider: str | None = None) -> bool:
    """Validate a video URL against the allowlist for its trusted provider.

    Agnes retains its exact-host allowlist. CogVideoX may additionally use
    HTTPS subdomains of UCloud's ufileos.com CDN, but only when the persisted
    job is tagged as CogVideoX or the internal downloader explicitly passes
    that provider. This avoids globally trusting UCloud for unrelated jobs.
    """
    try:
        parsed = urlparse(str(url or ""))
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.port not in (None, 443):
            return False
        host = parsed.hostname.lower().rstrip(".")
        if host in ALLOWED_DOWNLOAD_HOSTS:
            return True
        is_cogvideox = (str(provider or "").strip().lower() == "cogvideox-flash"
                        or _is_cogvideox_job(job))
        if not is_cogvideox:
            return False
        return any(host.endswith(suffix) and host != suffix[1:]
                   for suffix in COGVIDEOX_ALLOWED_DOWNLOAD_SUFFIXES)
    except (TypeError, ValueError):
        return False


def _cogvideox_apply_poll_to_job(job: dict, info: dict) -> dict:
    updated = dict(job)
    status = info.get("status") or "processing"
    updated["status"] = status
    updated["progress"] = info.get("progress", 50)
    if info.get("video_url"):
        updated["url"] = info["video_url"]
        updated["video_url"] = info["video_url"]
    if status == "succeeded" and updated.get("video_url"):
        updated["output_url"] = updated["video_url"]
    if status == "failed":
        updated["error"] = info.get("error") or "CogVideoX task failed"
        updated["message"] = updated["error"]
    return updated


def _seg_cache_lock(jid: str, seg_index: int) -> threading.Lock:
    key = (jid, seg_index)
    with _seg_cache_locks_guard:
        lock = _seg_cache_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _seg_cache_locks[key] = lock
        return lock


def _prepare_ai2_plan_for_submission(plan: dict, target_seconds: int, source_prompt: str):
    """Validate AI2's server-held plan structurally without delegating its semantic verdict to legacy preflight."""
    if not isinstance(plan, dict):
        raise ValueError("AI 导演方案结构无效")
    gate = plan.get("ai_quality_gate")
    if not isinstance(gate, dict) or gate.get("status") != "pass" or gate.get("delivery_allowed") is not True:
        raise ValueError("AI 导演五审质量门未通过")
    if int(plan.get("target_seconds") or 0) != int(target_seconds):
        raise ValueError("AI 导演方案时长与任务不匹配")
    if int(plan.get("version") or 0) != storyboard_director.PLAN_VERSION:
        raise ValueError("AI 导演方案版本不受支持")
    # validate_plan enforces the existing production structural schema. Its
    # keyword/preflight result is retained only as diagnostics for AI2 plans.
    storyboard_director.validate_plan(
        copy.deepcopy(plan), int(target_seconds),
        plan.get("characters") if isinstance(plan.get("characters"), list) else [],
        str(source_prompt or plan.get("source_prompt") or ""))
    prompt_plan = copy.deepcopy(plan)
    prompt_plan.pop("preflight", None)
    prompts = storyboard_director.build_segment_prompts(prompt_plan)
    if len(prompts) != int(target_seconds) // SEGMENT_SECONDS:
        raise ValueError("AI 导演方案分段数量不正确")
    return prompt_plan, prompts


# Lock for thread-safe jobs.json read/write
_jobs_lock = threading.Lock()

# Append-only AI director planning audit; excludes API tokens and full user prompt.
_director_audit_lock = threading.Lock()
_DIRECTOR_AUDIT_FILE = DATA / "director-audit.jsonl"

# New AI Director tasks use v2 output contracts in a shadow-only validation pass.
# Existing tasks without an explicit version continue to be treated as IR v1.
_NEW_AI_DIRECTOR_IR_CONTRACT_VERSION = 2
_AI_DIRECTOR_V2_ROLE_PROFILE_PATH = ROOT / "video_architecture" / "candidates" / "p7_root_cause_repair_20261121" / "ai_director_team_p7_rca_candidate.py"
_AI_DIRECTOR_V2_ROLE_PROFILE = None
_AI_DIRECTOR_V2_PROFILE_LAST_STATUS = "not_loaded"
_AI_DIRECTOR_V2_ROLE_PROFILE_LOCK = threading.RLock()
_AI_DIRECTOR_P7_V2_SHADOW_FILE = DATA / "director-p7-v2-shadow.jsonl"
_AI_DIRECTOR_P7_V2_SHADOW_LOCK = threading.Lock()


def _new_ai_director_ir_contract_version() -> int:
    """Default new tasks to v2 shadow; an explicit false config switch rolls back to v1."""
    return 1 if cfg().get("ai_director_p7_v2_shadow_enabled", True) is False else _NEW_AI_DIRECTOR_IR_CONTRACT_VERSION


def _load_ai_director_v2_role_profile():
    """Load the isolated v2 prompt/schema profile without activating its v2 hard gate."""
    global _AI_DIRECTOR_V2_ROLE_PROFILE
    if _AI_DIRECTOR_V2_ROLE_PROFILE is not None:
        return _AI_DIRECTOR_V2_ROLE_PROFILE
    if not _AI_DIRECTOR_V2_ROLE_PROFILE_PATH.is_file():
        raise RuntimeError("p7_v2_role_profile_missing")
    module_name = "_agnes_video_p7_v2_role_profile"
    cached = sys.modules.get(module_name)
    if cached is not None:
        _AI_DIRECTOR_V2_ROLE_PROFILE = cached
        return cached
    spec = importlib.util.spec_from_file_location(module_name, str(_AI_DIRECTOR_V2_ROLE_PROFILE_PATH))
    if spec is None or spec.loader is None:
        raise RuntimeError("p7_v2_role_profile_unloadable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    _AI_DIRECTOR_V2_ROLE_PROFILE = module
    return module


def _run_ai_director_for_contract(prompt, target_seconds, model, token, call_fn,
                                  *, contract_version=1, characters=None,
                                  checkpoint_fn=None, resume_state=None):
    """Run the unchanged v1 planner with v2 output contracts only for v2-tagged tasks.

    The existing v1 validator/review gate remains the delivery authority. The v2
    profile adds camera-coverage evidence to the same role calls; no duplicate
    planning or reviewer model calls are introduced. Global role definitions are
    restored in a finally block and protected by a lock around the single worker.
    """
    if contract_version == 1:
        return ai_director_team.run_ai_director(
            prompt, target_seconds, model, token, call_fn, characters=characters,
            checkpoint_fn=checkpoint_fn, resume_state=resume_state)
    if contract_version != 2:
        raise ai_director_task_store.TaskStoreError("unsupported_director_ir_contract_version")
    global _AI_DIRECTOR_V2_PROFILE_LAST_STATUS
    with _AI_DIRECTOR_V2_ROLE_PROFILE_LOCK:
        try:
            profile = _load_ai_director_v2_role_profile()
            prompt_roles = ("storyboard_director", "action_director", "continuity_supervisor",
                            "cinematographer", "repair_director", "continuity_reviewer",
                            "cinematography_reviewer", "video_feasibility_reviewer")
            schema_roles = ("storyboard_director", "cinematographer", "repair_director")
            if (not all(role in profile.ROLE_PROMPTS for role in prompt_roles) or
                    not all(role in profile.ROLE_OUTPUTS for role in schema_roles)):
                raise RuntimeError("p7_v2_role_profile_incomplete")
            _AI_DIRECTOR_V2_PROFILE_LAST_STATUS = "active"
        except Exception:
            # Shadow rollout must never make the legacy v1 planning path unavailable.
            _AI_DIRECTOR_V2_PROFILE_LAST_STATUS = "v1_fallback"
            return ai_director_team.run_ai_director(
                prompt, target_seconds, model, token, call_fn, characters=characters,
                checkpoint_fn=checkpoint_fn, resume_state=resume_state)
        original_prompts = {role: ai_director_team.ROLE_PROMPTS[role] for role in prompt_roles}
        original_schemas = {role: ai_director_team.ROLE_OUTPUTS[role] for role in schema_roles}
        original_shot_fields = ai_director_team.SHOT_FIELDS
        original_repair_fields = ai_director_team.REPAIR_FIELDS
        try:
            for role in prompt_roles:
                ai_director_team.ROLE_PROMPTS[role] = profile.ROLE_PROMPTS[role]
            for role in schema_roles:
                ai_director_team.ROLE_OUTPUTS[role] = profile.ROLE_OUTPUTS[role]
            ai_director_team.SHOT_FIELDS = copy.deepcopy(profile.SHOT_FIELDS)
            ai_director_team.REPAIR_FIELDS = set(profile.REPAIR_FIELDS)
            return ai_director_team.run_ai_director(
                prompt, target_seconds, model, token, call_fn, characters=characters,
                checkpoint_fn=checkpoint_fn, resume_state=resume_state)
        finally:
            for role, value in original_prompts.items():
                ai_director_team.ROLE_PROMPTS[role] = value
            for role, value in original_schemas.items():
                ai_director_team.ROLE_OUTPUTS[role] = value
            ai_director_team.SHOT_FIELDS = original_shot_fields
            ai_director_team.REPAIR_FIELDS = original_repair_fields


def _write_ai_director_p7_v2_shadow(task_id: str, plan: dict) -> dict | None:
    """Append a bounded, read-only P7 v2 result; it never changes the v1 delivery gate."""
    try:
        from video_architecture.p7_root_cause_candidate_20261121.pipeline import run_p7 as run_p7_v2
        result = run_p7_v2(plan)
        rows = []
        for issue in (result.get("issues") or [])[:120]:
            if not isinstance(issue, dict):
                continue
            rows.append({key: issue.get(key) for key in ("rule_id", "field_path", "severity", "message")})
        record = {
            "schema": 1, "timestamp": int(time.time()), "task_id": str(task_id),
            "director_ir_contract_version": 2, "ir_version": result.get("ir_version"),
            "mode": "shadow_only", "delivery_gate_authority": "p7_v1_ai_director_quality_gate",
            "status": result.get("status"), "role_profile_status": _AI_DIRECTOR_V2_PROFILE_LAST_STATUS,
            "issue_count": result.get("final_issue_count"),
            "initial_issue_count": result.get("initial_issue_count"), "issues": rows,
            "source_unchanged": result.get("source_unchanged") is True,
            "shadow_provider_calls": result.get("provider_calls", 0),
            "shadow_vision_calls": result.get("vision_calls", 0),
            "shadow_video_calls": result.get("video_calls", 0),
            "shadow_internal_persistent_writes": result.get("persistent_writes", 0),
            "shadow_five_review_calls": result.get("five_review_calls", 0),
            "shadow_log_append_only": True,
        }
    except Exception as exc:
        record = {
            "schema": 1, "timestamp": int(time.time()), "task_id": str(task_id),
            "director_ir_contract_version": 2, "ir_version": "p7.director-ir.v2",
            "mode": "shadow_only", "delivery_gate_authority": "p7_v1_ai_director_quality_gate",
            "status": "shadow_error", "role_profile_status": _AI_DIRECTOR_V2_PROFILE_LAST_STATUS,
            "error_type": type(exc).__name__,
            "shadow_provider_calls": 0, "shadow_vision_calls": 0, "shadow_video_calls": 0,
            "shadow_internal_persistent_writes": 0, "shadow_five_review_calls": 0,
            "shadow_log_append_only": True,
        }
    try:
        line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with _AI_DIRECTOR_P7_V2_SHADOW_LOCK:
            fd = os.open(str(_AI_DIRECTOR_P7_V2_SHADOW_FILE), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.fchmod(fd, 0o600)
                view = memoryview(line)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
        return record
    except Exception:
        return None

_ai_director_task_wake = threading.Event()
_ai_director_task_stop = threading.Event()
_ai_director_task_thread = None
_AI_DIRECTOR_FREEZE_MARKER = DATA / ".ai-director-frozen"


def _ai_director_is_frozen() -> bool:
    """A persistent local marker freezes planning while preserving task history."""
    try:
        return os.path.lexists(str(_AI_DIRECTOR_FREEZE_MARKER))
    except Exception:
        return True


def _write_director_audit(plan, *, model="", outcome="completed", error_code=None):
    try:
        plan = plan if isinstance(plan, dict) else {}
        qa = plan.get("preflight") if isinstance(plan.get("preflight"), dict) else {}
        repair = plan.get("auto_repair") if isinstance(plan.get("auto_repair"), dict) else {}
        shots = plan.get("shots") if isinstance(plan.get("shots"), list) else []
        handoffs = []
        for i, shot in enumerate(shots):
            if not isinstance(shot, dict):
                continue
            nxt = shots[i + 1] if i + 1 < len(shots) and isinstance(shots[i + 1], dict) else {}
            handoffs.append({
                "shot": shot.get("shot_number", i + 1),
                "from_location": str(shot.get("location") or "")[:180],
                "transition_to_next": str(shot.get("transition_to_next") or "")[:400],
                "to_location": str(nxt.get("location") or "")[:180],
            })
        record = {
            "schema": 1,
            "event_id": uuid.uuid4().hex,
            "timestamp": int(time.time()),
            "outcome": str(outcome)[:32],
            "error_code": str(error_code)[:80] if error_code else None,
            "title": str(plan.get("title") or "")[:100],
            "target_seconds": plan.get("target_seconds"),
            "model": str(model or plan.get("director_model") or "")[:80],
            "fingerprint": str(plan.get("fingerprint") or "")[:80],
            "preflight": {
                "status": qa.get("status"),
                "blocking_count": qa.get("blocking_count"),
                "warning_count": qa.get("warning_count"),
                "issues": [
                    {k: x.get(k) for k in ("level", "code", "shot", "beat", "message",
                                              "from_shot", "from_location", "to_location") if k in x}
                    for x in qa.get("issues") or [] if isinstance(x, dict)
                ][:40],
            },
            "auto_repair": {
                "attempts": repair.get("attempts", 0),
                "max_attempts": repair.get("max_attempts", 0),
                "status": repair.get("status"),
                "history": repair.get("history", [])[:3],
            },
            "handoffs": handoffs[:6],
            "video_tasks_created": 0,
            "video_quota_used_seconds": 0,
        }
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _director_audit_lock:
            fd = os.open(str(_DIRECTOR_AUDIT_FILE), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        return True
    except Exception:
        # Audit failure must never turn a valid plan into a failed plan.
        return False

def _process_ai_director_task(task: dict) -> None:
    """Execute one persisted AI2 planning task; never creates a video job."""
    task_id = str(task.get("task_id") or "")
    payload = task.get("input") if isinstance(task.get("input"), dict) else {}
    prompt = str(payload.get("prompt") or "").strip()
    target_seconds = int(payload.get("target_seconds") or 0)
    model = str(payload.get("model") or "")
    characters = payload.get("characters") if isinstance(payload.get("characters"), list) else []
    contract_version = task.get("director_ir_contract_version", 1)
    if isinstance(contract_version, bool) or contract_version not in (1, 2):
        contract_version = 0
    try:
        if contract_version not in (1, 2):
            raise ai_director_task_store.TaskStoreError("unsupported_director_ir_contract_version")
        upstream_token = cfg().get("token", "")
        if not upstream_token:
            raise ai_director_task_store.TaskStoreError("尚未配置 Agnes 上游 API Key")
        resume_state = task.get("resume_state") if isinstance(task.get("resume_state"), dict) else {}
        def checkpoint(stage, state):
            if not ai_director_task_store.checkpoint_task(DATA, task_id, stage, state):
                raise ai_director_task_store.TaskStoreError("策划任务状态已变化，停止写入检查点")
        plan = _run_ai_director_for_contract(
            prompt, target_seconds, model, upstream_token, call,
            contract_version=contract_version, characters=characters,
            checkpoint_fn=checkpoint, resume_state=resume_state)
        plan["director_ir_contract_version"] = contract_version
        if contract_version == 2:
            # Advisory-only v2 validation: exceptions and blockers never alter v1 delivery.
            shadow_record = _write_ai_director_p7_v2_shadow(task_id, plan)
            plan["p7_v2_shadow_validation"] = {
                "mode": "shadow_only", "ir_version": "p7.director-ir.v2",
                "status": (shadow_record or {}).get("status", "shadow_log_failed"),
                "issue_count": (shadow_record or {}).get("issue_count"),
                "delivery_gate_authority": "p7_v1_ai_director_quality_gate",
            }
        # P5 is opt-in, advisory-only, and fail-open. It runs before the
        # existing gate read but cannot alter the plan or delivery decision.
        try:
            shadow_config = cfg()
            if shadow_config.get("ai_director_p5_shadow_enabled") is True:
                import sys
                candidate_module_dir = str(ROOT / "video_architecture" / "candidates" / "canonical_world_state_p0_20261120")
                if candidate_module_dir not in sys.path:
                    sys.path.insert(0, candidate_module_dir)
                from video_architecture.candidates.canonical_world_state_p0_20261120 import shadow_observer, shadow_sink
                p6_enabled = shadow_config.get("ai_director_p6_shadow_enabled") is True
                p6_1_enabled = shadow_config.get("ai_director_p6_1_shadow_enabled") is True
                p6_2_enabled = shadow_config.get("ai_director_p6_2_shadow_enabled") is True
                validators = []
                if p6_enabled or p6_1_enabled or p6_2_enabled:
                    # P6 is the common baseline; P6.2 always includes P6.1 as its control.
                    try:
                        from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6 import run_legacy_plan_p6
                        validators.append(("p6", run_legacy_plan_p6))
                    except Exception:
                        pass
                    if p6_1_enabled or p6_2_enabled:
                        try:
                            from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6_1 import run_legacy_plan_p6_1
                            validators.append(("p6_1", run_legacy_plan_p6_1))
                        except Exception:
                            pass
                    if p6_2_enabled:
                        try:
                            from video_architecture.candidates.canonical_world_state_p0_20261120.offline_pipeline_p6_2 import run_legacy_plan_p6_2
                            validators.append(("p6_2", run_legacy_plan_p6_2))
                        except Exception:
                            pass
                else:
                    validators.append(("p4_legacy", None))
                production_outcome = "completed" if isinstance(plan, dict) and isinstance(plan.get("ai_quality_gate"), dict) and plan["ai_quality_gate"].get("status") == "pass" and plan["ai_quality_gate"].get("delivery_allowed") is True else "blocked"
                for validator_profile, validator in validators:
                    try:
                        shadow_report = shadow_observer.observe_completed_plan(
                            plan, prompt, enabled=True, validator=validator)
                        shadow_report["validator_profile"] = validator_profile
                        shadow_report["event_id"] = hashlib.sha256(
                            (validator_profile + ":" + str(shadow_report.get("event_id") or "")).encode("utf-8")).hexdigest()
                        shadow_sink.append_shadow_report(
                            DATA, shadow_report, production_outcome=production_outcome)
                    except Exception:
                        # Each shadow profile is isolated; one failure must not skip the other.
                        continue
        except Exception:
            # Shadow imports, validation and logging must never affect production.
            pass
        gate = plan.get("ai_quality_gate") if isinstance(plan, dict) else None
        if not isinstance(gate, dict) or gate.get("status") != "pass" or gate.get("delivery_allowed") is not True:
            _write_director_audit(plan, model=model, outcome="blocked", error_code="ai2_quality_gate_blocked")
            ai_director_task_store.fail_task(DATA, task_id, "AI 导演 2.0 五审未全部通过；未签发视频方案凭据")
            return
        _prepare_ai2_plan_for_submission(plan, target_seconds, prompt)
        issued = ai_director_plan_store.create_plan(
            DATA, "", plan, prompt, target_seconds, model,
            characters=characters, owner_sha256=str(task.get("owner_sha256") or ""))
        _write_director_audit(plan, model=plan.get("director_model", ""), outcome="completed")
        if not ai_director_task_store.complete_task(
                DATA, task_id, issued["plan_id"], issued["expires_at"], plan):
            # A plan left without a task pointer expires and is pruned normally.
            raise ai_director_task_store.TaskStoreError("策划任务已不处于运行状态")
    except ai_director_team.AIDirectorError as exc:
        _write_director_audit({}, model="agnes-3.0-flash", outcome="failed", error_code="ai2_director_error")
        ai_director_task_store.fail_task(DATA, task_id, str(exc))
    except ai_director_task_store.TaskStoreError as exc:
        ai_director_task_store.fail_task(DATA, task_id, str(exc))
    except ai_director_plan_store.PlanStoreError as exc:
        ai_director_task_store.fail_task(DATA, task_id, "AI 导演方案无法安全保存：" + str(exc))
    except (TypeError, ValueError) as exc:
        ai_director_task_store.fail_task(DATA, task_id, str(exc)[:300] or "策划参数无效")
    except Exception:
        _write_director_audit({}, model="agnes-3.0-flash", outcome="failed", error_code="ai2_upstream_or_internal_error")
        ai_director_task_store.fail_task(DATA, task_id, "AI 导演 2.0 请求失败；没有创建视频任务，请检查服务日志")


def _ai_director_task_worker_loop():
    while not _ai_director_task_stop.is_set():
        if _ai_director_is_frozen():
            _ai_director_task_wake.wait(2.0)
            _ai_director_task_wake.clear()
            continue
        task = None
        try:
            task = ai_director_task_store.claim_next_task(DATA)
        except Exception:
            task = None
        if task is None:
            _ai_director_task_wake.wait(2.0)
            _ai_director_task_wake.clear()
            continue
        _process_ai_director_task(task)


def start_ai_director_task_worker():
    """Recover checkpointed work and start the single-process AI2 queue worker."""
    global _ai_director_task_thread
    if _ai_director_is_frozen():
        print("AI Director planner frozen; queued task records are preserved")
        return
    ai_director_task_store.recover_running_tasks(DATA)
    if _ai_director_task_thread and _ai_director_task_thread.is_alive():
        _ai_director_task_wake.set()
        return
    _ai_director_task_stop.clear()
    _ai_director_task_thread = threading.Thread(
        target=_ai_director_task_worker_loop, name="agnes-ai-director-planner", daemon=True)
    _ai_director_task_thread.start()
    _ai_director_task_wake.set()


# One process-wide video-create queue. The timestamp is persisted so a process
# restart cannot accidentally burst-submit all waiting segments.
_video_create_lock = threading.Lock()
_video_poll_lock = threading.Lock()
_video_scheduler_wake = threading.Event()
_video_scheduler_stop = threading.Event()
_video_scheduler_thread = None
_video_status_poller_wake = threading.Event()
_video_status_poller_stop = threading.Event()
_video_status_poller_thread = None
_video_status_poller_last_at = 0.0

# Stage C P4 production bridge. The global canary flag and per-project
# approval are both false by default; no provider request occurs without both.
_p4_execution_wake = threading.Event()
_p4_execution_stop = threading.Event()
_p4_execution_thread = None
_p4_bridge_instance = None
_video_status_poller_min_interval = 5.0
_consistency_worker_wake = threading.Event()
_consistency_worker_stop = threading.Event()
_consistency_worker_thread = None
_director_quality_wake = threading.Event()
_director_quality_stop = threading.Event()
_director_quality_thread = None
_auto_merge_worker_wake = threading.Event()
_auto_merge_worker_stop = threading.Event()
_auto_merge_worker_thread = None
VIDEO_CREATE_MAX_ATTEMPTS = 5

# Task-level merge mutex registry: guards the lock registry with a short-held
# global lock; each jid gets its own threading.Lock() so concurrent requests
# for the SAME task are serialized, while FFmpeg (up to 300s) is never held
# under _jobs_lock.
_merge_task_locks = {}
_merge_task_locks_guard = threading.Lock()


def _merge_task_lock(jid: str) -> threading.Lock:
    """Return a stable per-jid lock object.

    Locks are intentionally cached for the process lifetime. Removing the
    registry entry after one request would create a race where a waiting
    thread holds the old lock while a new request creates a second lock for
    the same jid.
    """
    with _merge_task_locks_guard:
        lock = _merge_task_locks.get(jid)
        if lock is None:
            lock = threading.Lock()
            _merge_task_locks[jid] = lock
        return lock


def _merge_release_task_lock(jid: str) -> None:
    """Compatibility hook.

    Task locks are kept in the registry for the process lifetime, so there is
    nothing to delete here.  Keeping this function makes call sites obvious
    without reintroducing a lock-registry race.
    """
    return


def _fresh_merge_output_path(jid: str) -> Path:
    """Return a UUID-based output path so distinct requests never collide on
    the same timestamped file and never overwrite each other's output."""
    return OUT / ("lv_%s_merged_%s.mp4" % (jid, uuid.uuid4().hex))


def _is_valid_merged_file(value) -> bool:
    """True only when value resolves to a non-empty regular file inside OUT.
    Rejects relative paths that escape OUT, absolute paths outside OUT,
    non-files, symlinks that resolve outside OUT, and zero-byte files."""
    if not isinstance(value, str) or not value:
        return False
    p = Path(value)
    if not p.is_absolute():
        p = OUT / p
    try:
        resolved = p.resolve()
        resolved.relative_to(OUT.resolve())
    except (ValueError, OSError):
        return False
    try:
        return resolved.is_file() and resolved.stat().st_size > 0
    except OSError:
        return False


def _is_visual_setting_sentence(sentence: str) -> bool:
    """Conservative check: a sentence is a visual-setting fragment only when it
    contains visual/setting keywords AND does not contain action/plot markers.

    This prevents sentences like '她在雨夜城市街头追逐凶手' from being
    misclassified as shared visual context.
    """
    visual_markers = (
        "场景", "风格", "服装", "光线", "色调",
        "电影感", "浅景深", "视觉风格",
    )
    action_markers = (
        "追逐", "跑", "走", "跳", "打", "杀", "逃", "攻击", "移动",
        "出现", "消失", "离开", "进入", "走出", "停下", "转头",
        "抬头", "低头", "伸手", "拿起", "放下", "推开", "拉开",
        "打开", "关闭", "喊", "叫", "哭", "笑", "说话", "喊叫",
    )
    has_visual = any(m in sentence for m in visual_markers)
    has_action = any(m in sentence for m in action_markers)
    return has_visual and not has_action


def _split_storyboard_text(full_prompt: str):
    """Split a storyboard prompt into a stable visual context and story beats.

    This is intentionally deterministic and lightweight. It is not a general
    narrative parser and does not claim to understand arbitrary stories.

    Conservative rule: a sentence is treated as a shared-visual fragment only
    when it contains visual/setting keywords AND no obvious action/plot
    markers. Sentences containing action verbs are always kept as plot beats
    even if they also mention scene words such as 雨夜/城市/镜头.
    """
    normalized = full_prompt.replace("\r", "").strip()
    sentence_beats = [
        re.sub(r"^第\d+/\d+镜[：:]?\s*", "", part).strip()
        for part in re.split(r"[。；;！!？?\n]+", normalized)
        if part.strip()
    ]

    shared_fragments = []
    plot_beats = []
    for beat in sentence_beats:
        if _is_visual_setting_sentence(beat):
            shared_fragments.append(beat)
        else:
            plot_beats.append(beat)

    if shared_fragments:
        shared_context = " ".join(shared_fragments)[:160].strip()
    else:
        # No pure visual-setting fragment was found.  Only fall back to a
        # short leading slice when it does NOT contain an action marker,
        # otherwise leave the shared prefix empty to avoid duplicating plot
        # text into the context line.
        action_markers = (
            "追逐", "跑", "走", "跳", "打", "杀", "逃", "攻击", "移动",
            "出现", "消失", "离开", "进入", "走出", "停下", "转头",
            "抬头", "低头", "伸手", "拿起", "放下", "推开", "拉开",
            "打开", "关闭", "喊", "叫", "哭", "笑", "说话", "喊叫",
        )
        candidate = normalized[:60].strip()
        shared_context = candidate if not any(m in candidate for m in action_markers) else ""

    # If all sentences were classified as plot beats (no shared fragment),
    # the shared context is the first clause; ensure it is not identical to
    # the first plot beat to avoid double-printing the same content.
    if not plot_beats:
        plot_beats = [b for b in sentence_beats if b != shared_context]

    return shared_context, plot_beats


def _allocate_storyboard_beats(plot_beats, num_segments):
    """Distribute story beats across segments deterministically.

    Beats are assigned in original order to consecutive slots. When there are
    more beats than segments, beats are grouped by equal-size chunks so the
    global order across segments is preserved. When there are fewer beats
    than segments, the remaining segments get conservative continuation
    placeholders without inventing new plot events.
    """
    if not plot_beats:
        return [
            "信息不足：保持首镜动作与视觉基调，不引入新情节"
            if i == 0
            else "信息不足：延续上一镜头，不引入新情节"
            for i in range(num_segments)
        ]

    grouped = [""] * num_segments
    chunk_size = max(1, len(plot_beats) // num_segments)
    for i in range(num_segments):
        start = i * chunk_size
        if i == num_segments - 1:
            end = len(plot_beats)
        else:
            end = start + chunk_size
        chunk = plot_beats[start:end]
        grouped[i] = "；".join(chunk)

    if len(plot_beats) < num_segments:
        for i in range(len(plot_beats), num_segments):
            if i == num_segments - 1:
                grouped[i] = "信息不足：收束画面，保持已有视觉基调，不引入新情节"
            else:
                grouped[i] = "信息不足：延续上一镜头，不引入新情节"

    return [g.strip() for g in grouped]


def build_segment_prompts(full_prompt: str, num_segments: int) -> list:
    """Build ordered per-segment storyboard prompts for long-video creation.

    This is a deliberately conservative, rule-based helper. It keeps a shared
    appearance/scene/style prefix consistent, distributes plot beats across
    the requested number of segments, and adds deterministic continuation or
    closing beats when the source text is too short to fill every segment.

    It does not call an LLM and does not claim to understand arbitrary
    narrative structure.
    """
    if not isinstance(full_prompt, str):
        full_prompt = str(full_prompt or "")
    full_prompt = full_prompt.strip()
    if not full_prompt:
        raise ValueError("full_prompt must be a non-empty string")
    if num_segments not in (3, 6):
        raise ValueError("num_segments must be 3 or 6")

    shared_context, plot_beats = _split_storyboard_text(full_prompt)
    beats = _allocate_storyboard_beats(plot_beats, num_segments)

    prompts = []
    for i in range(num_segments):
        label = "第%d/%d镜" % (i + 1, num_segments)
        prompts.append("%s\n%s：%s" % (shared_context, label, beats[i]))

    return prompts


# ---- FFmpeg helpers (independent, testable) ----

def ffmpeg_available() -> bool:
    """Return True if ffmpeg binary is on PATH."""
    return shutil.which("ffmpeg") is not None


def validate_segment_files(files: list) -> dict:
    """Validate that all downloaded segments look like real video files.
    Returns {"ok": bool, "errors": [...]}
    """
    errors = []
    for i, f in enumerate(files):
        p = Path(f)
        if not p.exists() or p.stat().st_size == 0:
            errors.append("segment %d: file missing or empty" % i)
            continue
        # Simple header check: MP4 files start with 'ftyp' at offset 4
        try:
            with open(p, "rb") as fh:
                head = fh.read(12)
            if len(head) < 12 or head[4:8] != b"ftyp":
                errors.append("segment %d: not a valid MP4 file" % i)
        except Exception:
            errors.append("segment %d: unreadable file" % i)
    return {"ok": len(errors) == 0, "errors": errors}


def merge_segments_ffmpeg(segment_files: list, output_path: Path) -> dict:
    """Concatenate video segments using FFmpeg.
    Returns {"ok": bool, "error": str|None, "output": str|None}
    """
    if not ffmpeg_available():
        return {"ok": False, "error": "FFmpeg not installed on this host", "output": None}
    # Build concat list file
    list_fd, list_path = tempfile.mkstemp(suffix=".txt", dir=str(OUT))
    try:
        os.close(list_fd)
        lines = ["file '%s'" % f.replace("'", "'\\''") for f in segment_files]
        Path(list_path).write_text("\n".join(lines) + "\n")
        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", list_path,
            "-c", "copy",
            str(output_path),
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=300)
        if r.returncode != 0:
            stderr_tail = (r.stderr or b"").decode(errors="replace")[-500:]
            return {"ok": False, "error": "ffmpeg exited %d: %s" % (r.returncode, stderr_tail), "output": None}
        if not output_path.exists() or output_path.stat().st_size == 0:
            return {"ok": False, "error": "merge output file missing or empty", "output": None}
        return {"ok": True, "error": None, "output": str(output_path)}
    except Exception as e:
        return {"ok": False, "error": "merge exception: %s" % e, "output": None}
    finally:
        try:
            os.unlink(list_path)
        except OSError:
            pass



def ffprobe_available() -> bool:
    """Return True if ffprobe is available for stream inspection."""
    return shutil.which("ffprobe") is not None


def build_timeline_merge_plan(parent: dict) -> dict:
    """Validate a long-job edit and resolve enabled clips in timeline order.

    Disabled segments are deliberately excluded from the completion and URL
    preconditions, so a failed/unfinished segment can be skipped by the user.
    """
    try:
        validated = timeline_model.validate_timeline(
            parent, copy.deepcopy(parent.get("edit")))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    ordered = sorted(validated["clips"], key=lambda clip: clip["order"])
    enabled = [clip for clip in ordered if clip.get("enabled") is True]
    if not enabled:
        return {"ok": False, "error": "至少需要启用一个片段"}

    segment_by_index = {}
    for seg in parent.get("segments", []):
        if not isinstance(seg, dict):
            continue
        idx = seg.get("index")
        if isinstance(idx, int) and not isinstance(idx, bool):
            if idx in segment_by_index:
                return {"ok": False, "error": "父任务包含重复分段索引"}
            segment_by_index[idx] = seg

    selected = []
    pending = []
    for clip in enabled:
        seg = segment_by_index.get(clip["seg_index"])
        if not seg:
            return {"ok": False, "error": "时间线引用的分段不存在"}
        if seg.get("status") != "succeeded":
            pending.append(clip["seg_index"])
            continue
        url = seg.get("url") or seg.get("video_url")
        if not isinstance(url, str) or not url:
            return {"ok": False, "error": "启用的分段缺少视频 URL"}
        source_id = seg.get("video_id") or seg.get("id") or url
        selected.append({
            "seg_index": clip["seg_index"],
            "source_id": str(source_id),
            "start": float(clip["start"]),
            "end": float(clip["end"]),
            "duration": float(clip["duration"]),
            "url": url,
        })

    if pending:
        return {
            "ok": False,
            "error": "启用的时间线分段尚未全部完成",
            "pending_segments": len(pending),
        }

    fingerprint_payload = [
        {"seg_index": item["seg_index"], "source_id": item["source_id"],
         "start": round(item["start"], 6), "end": round(item["end"], 6)}
        for item in selected
    ]
    fingerprint = hashlib.sha256(json.dumps(
        fingerprint_payload, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    return {
        "ok": True,
        "items": selected,
        "total_duration": validated["total_duration"],
        "fingerprint": fingerprint,
    }



def _merge_set_status(parent_id, status, error=None, expected_fingerprint=None):
    """Persist merge state without overwriting a concurrently edited timeline."""
    with _jobs_lock:
        jobs = jobs_load()
        parent = jobs.get(parent_id)
        if not isinstance(parent, dict) or not parent.get("long"):
            return False
        if expected_fingerprint is not None:
            current = build_timeline_merge_plan(parent)
            if not current.get("ok") or current.get("fingerprint") != expected_fingerprint:
                return False
        parent["merge_status"] = status
        parent["updated_at"] = int(time.time())
        if error:
            parent["merge_error"] = str(error)[:500]
        else:
            parent.pop("merge_error", None)
        jobs[parent_id] = parent
        jobs_save(jobs)
        return True


def _merge_long_video_job(parent_id, auto=False):
    """Run a validated timeline/FFmpeg merge for one long-video job."""
    task_lock = _merge_task_lock(parent_id)
    task_lock.acquire()
    tmp_dir = None
    out_path = None
    plan = None
    try:
        with _jobs_lock:
            jobs = jobs_load()
            parent = copy.deepcopy(jobs.get(parent_id))
        if not isinstance(parent, dict):
            return {"error": "找不到任务"}, 404
        if not parent.get("long"):
            return {"error": "仅长视频任务支持合并"}, 400
        if (parent.get("execution_v2") or {}).get("engine") == "p4":
            return {"error": "P4 canary 尚未接入 Stage D 的合并许可与整片 QA；当前只验证单段生成与轮询，禁止合并"}, 409
        if auto and parent.get("manual_merge_required") is True:
            return {"ok": True, "skipped": True, "reason": "manual merge approval required"}, 200
        if auto and parent.get("merge_status") != "queued":
            return {"ok": True, "skipped": True, "reason": "merge state changed"}, 200
        if parent.get("director_quality_enabled"):
            if int(parent.get("director_quality_mode") or 0) >= 2 and not phase3_gate.merge_gate(parent):
                return {"error": "第三阶段门禁要求每段质检通过或有明确人工批准；已阻止合成"}, 409
            qa = parent.get("director_quality") or {}
            qa_status = qa.get("status")
            if (qa_status not in ("pass", "pass_with_warnings") or qa.get("delivery_blocked")
                    or qa.get("human_review_required")):
                message = "自动质检门禁要求全部分段通过或自动复核通过；当前结果未满足条件，已阻止合成"
                if auto:
                    _merge_set_status(parent_id, "failed", message)
                return {"error": message, "quality_status": qa_status or "pending"}, 409

        plan = build_timeline_merge_plan(parent)
        if not plan.get("ok"):
            if auto:
                state = "pending" if plan.get("pending_segments") else "failed"
                _merge_set_status(parent_id, state, plan.get("error"))
            payload = {"error": plan.get("error") or "时间线不可合并"}
            if plan.get("pending_segments"):
                payload["pending_segments"] = plan["pending_segments"]
            return payload, 400

        if (parent.get("merge_status") == "merged"
                and parent.get("merged_edit_sha256") == plan["fingerprint"]
                and _is_valid_merged_file(parent.get("merged_file"))):
            return {
                "ok": True, "reused": True, "output_file": parent["merged_file"],
                "total_duration": plan["total_duration"],
            }, 200

        if not _merge_set_status(parent_id, "merging", expected_fingerprint=plan["fingerprint"]):
            return {"error": "时间线已发生变化，请刷新后重试"}, 409

        def fail(message, status_code=502):
            _merge_set_status(parent_id, "failed", message,
                              expected_fingerprint=plan["fingerprint"])
            return {"error": message}, status_code

        items = plan["items"]
        for item in items:
            parsed = urlparse(item["url"])
            if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
                return fail("视频 URL 不在允许的下载域名列表中", 400)

        if not ffmpeg_available() or not ffprobe_available():
            return fail("FFmpeg/ffprobe 未安装，无法执行时间线合并", 503)

        tmp_dir = OUT / ("merge_%s_%s" % (parent_id, uuid.uuid4().hex[:8]))
        tmp_dir.mkdir(parents=True, exist_ok=True)
        files = []
        merge_inputs = []
        for i, item in enumerate(items):
            dest = tmp_dir / ("clip_%02d_seg_%02d.mp4" % (i, item["seg_index"]))
            result = download_segment_limited(item["url"], dest)
            if not result["ok"]:
                return fail("第 %d 段下载失败：%s" %
                            (int(item["seg_index"]) + 1, result.get("error") or "未知错误"), 502)
            files.append(str(dest))
            merge_inputs.append({"path": str(dest), "start": item["start"], "end": item["end"]})

        validation = validate_segment_files(files)
        if not validation["ok"]:
            return fail("视频文件验证失败：" + "；".join(validation["errors"][:8]), 502)

        boundary_qa_report = None
        if parent.get("boundary_qa_enabled") is True:
            boundary_qa_report = video_boundary_qa.check_boundaries(merge_inputs)
            with _jobs_lock:
                qa_jobs = jobs_load()
                qa_parent = qa_jobs.get(parent_id)
                if not isinstance(qa_parent, dict):
                    return fail("边界质检期间任务记录消失", 404)
                qa_parent["boundary_qa"] = boundary_qa_report
                qa_parent["updated_at"] = int(time.time())
                qa_jobs[parent_id] = qa_parent
                jobs_save(qa_jobs)
            if boundary_qa_report.get("status") in ("fail", "unavailable"):
                approval = parent.get("boundary_qa_approval") or {}
                approved_fingerprint = str(approval.get("report_sha256") or "")
                current_fingerprint = video_boundary_qa.report_fingerprint(boundary_qa_report)
                if not (approval.get("approved") is True and approved_fingerprint == current_fingerprint):
                    failed_boundaries = [x for x in boundary_qa_report.get("boundaries", [])
                                         if x.get("status") in ("fail", "unavailable")]
                    detail = "；".join(
                        ("%d→%d:%s" % (x.get("left_segment", 0) + 1,
                                         x.get("right_segment", 0) + 1,
                                         x.get("similarity", x.get("error", "不可用"))))
                        for x in failed_boundaries[:5])
                    return fail("连续性边界质检未通过或无法完成，已阻止合并：" + detail, 409)

        out_path = _fresh_merge_output_path(parent_id)
        merge_result = merge_timeline_segments_ffmpeg(merge_inputs, out_path)
        if not merge_result["ok"]:
            return fail("时间线合并失败：" + str(merge_result.get("error") or "未知错误"), 502)
        if not _is_valid_merged_file(str(out_path)):
            out_path.unlink(missing_ok=True)
            return fail("FFmpeg 输出文件缺失、为空或路径无效", 502)

        stale_edit = False
        missing_job = False
        persisted = True
        with _jobs_lock:
            fresh_jobs = jobs_load()
            latest = fresh_jobs.get(parent_id)
            if not isinstance(latest, dict):
                missing_job = True
                persisted = False
            else:
                current_plan = build_timeline_merge_plan(latest)
                if (not current_plan.get("ok")
                        or current_plan.get("fingerprint") != plan["fingerprint"]):
                    stale_edit = True
                    persisted = False
                else:
                    latest["merge_status"] = "merged"
                    latest["merged_file"] = str(out_path)
                    latest["merged_size"] = out_path.stat().st_size
                    latest["merged_edit_sha256"] = plan["fingerprint"]
                    latest.pop("merge_error", None)
                    latest["updated_at"] = int(time.time())
                    try:
                        jobs_save(fresh_jobs)
                    except Exception:
                        persisted = False

        if stale_edit or missing_job:
            out_path.unlink(missing_ok=True)
            if stale_edit:
                return {"error": "时间线在合成期间发生变化，旧结果已丢弃；新时间线将重新合成"}, 409
            return {"error": "任务在合成期间已删除，输出已丢弃"}, 404

        payload = {"ok": True, "output_file": str(out_path),
                   "size_bytes": out_path.stat().st_size,
                   "total_duration": plan["total_duration"]}
        if boundary_qa_report is not None:
            payload["boundary_qa"] = boundary_qa_report
            if boundary_qa_report.get("status") == "review":
                payload["warning"] = "边界相似度处于人工复核区间；已合并但建议检查交界处"
        if not persisted:
            payload["warning"] = "文件已生成，但任务状态未持久化；刷新任务状态后核对"
        return payload, 200
    except Exception as exc:
        message = "自动合成异常：" + str(exc)[:400]
        if plan and plan.get("fingerprint"):
            _merge_set_status(parent_id, "failed", message,
                              expected_fingerprint=plan["fingerprint"])
        return {"error": message}, 500
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        task_lock.release()
        _merge_release_task_lock(parent_id)

def _probe_timeline_media(path: Path) -> dict:
    """Read video dimensions and audio presence without decoding the media."""
    result = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,width,height", "-of", "json", str(path),
    ], capture_output=True, timeout=30)
    if result.returncode != 0:
        detail = (result.stderr or b"").decode(errors="replace")[-300:]
        raise ValueError("ffprobe failed: %s" % detail)
    try:
        streams = json.loads((result.stdout or b"{}").decode(errors="replace")).get("streams", [])
    except (ValueError, AttributeError):
        raise ValueError("ffprobe returned invalid stream metadata")
    video = next((st for st in streams if st.get("codec_type") == "video"), None)
    if not video:
        raise ValueError("input has no video stream")
    width, height = video.get("width"), video.get("height")
    if not isinstance(width, int) or not isinstance(height, int) or width < 2 or height < 2:
        raise ValueError("input video dimensions are invalid")
    return {"width": width, "height": height,
            "has_audio": any(st.get("codec_type") == "audio" for st in streams)}


def merge_timeline_segments_ffmpeg(clip_files: list, output_path: Path) -> dict:
    """Trim, reorder, normalize and concatenate timeline clips with FFmpeg.

    Each input item is {path, start, end}. Re-encoding is intentional: packet
    copy cannot guarantee frame-accurate trims at arbitrary times. Video is
    normalized to the first clip's dimensions and 24 fps. If any clip has
    audio, clips without audio receive a silent track so concat stays valid.
    """
    if not ffmpeg_available():
        return {"ok": False, "error": "FFmpeg not installed on this host", "output": None}
    if not ffprobe_available():
        return {"ok": False, "error": "ffprobe not installed on this host", "output": None}
    if not isinstance(clip_files, list) or not clip_files:
        return {"ok": False, "error": "timeline contains no enabled clips", "output": None}

    prepared = []
    probes = []
    try:
        for i, item in enumerate(clip_files):
            if not isinstance(item, dict):
                raise ValueError("clip %d is invalid" % i)
            path = Path(item.get("path", ""))
            start, end = float(item.get("start")), float(item.get("end"))
            if not path.is_file() or path.stat().st_size <= 0:
                raise ValueError("clip %d file is missing or empty" % i)
            if start < 0 or end <= start:
                raise ValueError("clip %d trim range is invalid" % i)
            prepared.append({"path": path, "start": start, "end": end,
                             "duration": end - start})
            probes.append(_probe_timeline_media(path))
    except Exception as exc:
        return {"ok": False, "error": "timeline input validation failed: %s" % exc,
                "output": None}

    target_w = probes[0]["width"] - (probes[0]["width"] % 2)
    target_h = probes[0]["height"] - (probes[0]["height"] % 2)
    any_audio = any(probe["has_audio"] for probe in probes)
    cmd = ["ffmpeg", "-y"]
    for item in prepared:
        cmd.extend(["-i", str(item["path"])])

    audio_input_indexes = {}
    if any_audio:
        next_input = len(prepared)
        for i, (item, probe) in enumerate(zip(prepared, probes)):
            if probe["has_audio"]:
                audio_input_indexes[i] = i
            else:
                cmd.extend([
                    "-f", "lavfi", "-t", "%.6f" % item["duration"], "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=48000",
                ])
                audio_input_indexes[i] = next_input
                next_input += 1

    filters = []
    concat_inputs = []
    for i, (item, probe) in enumerate(zip(prepared, probes)):
        start, end, duration = item["start"], item["end"], item["duration"]
        filters.append(
            "[%d:v:0]trim=start=%.6f:end=%.6f,setpts=PTS-STARTPTS," \
            "scale=%d:%d:force_original_aspect_ratio=decrease," \
            "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=24,format=yuv420p[v%d]"
            % (i, start, end, target_w, target_h, target_w, target_h, i)
        )
        concat_inputs.append("[v%d]" % i)
        if any_audio:
            audio_input = audio_input_indexes[i]
            if probe["has_audio"]:
                audio_trim = "atrim=start=%.6f:end=%.6f" % (start, end)
            else:
                audio_trim = "atrim=duration=%.6f" % duration
            filters.append(
                "[%d:a:0]%s,asetpts=PTS-STARTPTS,aresample=48000," \
                "aformat=sample_fmts=fltp:channel_layouts=stereo," \
                "apad=whole_dur=%.6f,atrim=duration=%.6f[a%d]"
                % (audio_input, audio_trim, duration, duration, i)
            )
            concat_inputs.append("[a%d]" % i)

    if any_audio:
        filters.append("%sconcat=n=%d:v=1:a=1[outv][outa]" % (
            "".join(concat_inputs), len(prepared)))
    else:
        filters.append("%sconcat=n=%d:v=1:a=0[outv]" % (
            "".join(concat_inputs), len(prepared)))

    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[outv]",
                "-c:v", "libx264", "-preset", "superfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-threads", "2"])
    if any_audio:
        cmd.extend(["-map", "[outa]", "-c:a", "aac", "-b:a", "128k", "-ar", "48000"])
    cmd.extend(["-movflags", "+faststart", str(output_path)])

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.unlink(missing_ok=True)
        result = subprocess.run(cmd, capture_output=True, timeout=600)
        if result.returncode != 0:
            detail = (result.stderr or b"").decode(errors="replace")[-600:]
            output_path.unlink(missing_ok=True)
            return {"ok": False, "error": "ffmpeg exited %d: %s" % (
                result.returncode, detail), "output": None}
        if not output_path.is_file() or output_path.stat().st_size <= 0:
            output_path.unlink(missing_ok=True)
            return {"ok": False, "error": "merge output file missing or empty", "output": None}
        return {"ok": True, "error": None, "output": str(output_path)}
    except subprocess.TimeoutExpired:
        output_path.unlink(missing_ok=True)
        return {"ok": False, "error": "ffmpeg merge timed out", "output": None}
    except Exception as exc:
        output_path.unlink(missing_ok=True)
        return {"ok": False, "error": "merge exception: %s" % exc, "output": None}


def download_segment(url: str, dest: Path) -> dict:
    """SSRF-safe download of a video segment from an allowed host.
    Returns {"ok": bool, "error": str|None}
    """
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return {"ok": False, "error": "only HTTPS downloads allowed"}
    if parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        return {"ok": False, "error": "host not in allowed download list"}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AgnesVideo/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".part")
            with open(tmp, "wb") as out:
                shutil.copyfileobj(resp, out, length=1024 * 1024)
            tmp.rename(dest)
        return {"ok": True, "error": None}
    except Exception as e:
        return {"ok": False, "error": "download failed: %s" % e}


# ---- Segment cache helpers (new for timeline editor Phase 1) ----

class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject all automatic redirects (301/302/303/307/308) to prevent
    SSRF bypass via redirect to disallowed hosts.  Segment cache URLs are
    expected to be stable CDN/object-storage URLs with no redirect dependency.
    """
    def http_error_301(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, "redirect not allowed", headers, fp)
    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


def download_segment_limited(url: str, dest: Path,
                            max_bytes: int = SEGMENT_MAX_BYTES,
                            provider: str | None = None) -> dict:
    """Download a segment with a hard byte cap enforced *during* the copy.

    If the stream exceeds ``max_bytes`` the download is aborted mid-copy and
    the .part file is cleaned up.  Returns {"ok": bool, "error": str|None}.
    """
    if not _is_allowed_video_source(url, provider=provider):
        return {"ok": False, "error": "video host not in provider allowlist"}
    tmp = dest.with_suffix(".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AgnesVideo/1.0"})
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(req, timeout=120) as resp:
            dest.parent.mkdir(parents=True, exist_ok=True)
            total = 0
            try:
                with open(tmp, "wb") as out:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            tmp.unlink(missing_ok=True)
                            return {"ok": False, "error": "download exceeds max size"}
                        out.write(chunk)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        tmp.rename(dest)
        return {"ok": True, "error": None}
    except Exception as e:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return {"ok": False, "error": "download failed: %s" % e}


def probe_video_duration(path: Path):
    """Return actual video duration in seconds via local ffprobe, or None.

    Uses ``ffprobe -v quiet -show_entries format=duration -of default=noprint_wrappers=1``.
    No network calls.  Returns None when ffprobe is missing or probe fails.
    """
    if not path.is_file() or path.is_symlink() or shutil.which("ffprobe") is None:
        return None
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet",
             "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1",
             str(path)],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0:
            return None
        value = float(r.stdout.strip())
        return value if value >= 0 else None
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def parse_range_header(value: str, total_size: int):
    """Parse a single-range HTTP Range header.

    Returns:
        ("full", None, None) if no Range header was supplied.
        ("valid", start, end) inclusive 0-based byte offsets for legal Range.
        ("invalid", None, None) for malformed or unsatisfiable Range.
    """
    if not value:
        return ("full", None, None)
    if not value.startswith("bytes="):
        return ("invalid", None, None)
    spec = value[6:]
    if "," in spec:
        return ("invalid", None, None)
    if "-" not in spec:
        return ("invalid", None, None)
    left, right = spec.split("-", 1)
    try:
        if left == "" and right == "":
            return ("invalid", None, None)
        if left == "":
            suffix = int(right)
            if suffix <= 0:
                return ("invalid", None, None)
            start = max(0, total_size - suffix)
            return ("valid", start, total_size - 1)
        start = int(left)
        if start >= total_size:
            return ("invalid", None, None)
        if right == "":
            return ("valid", start, total_size - 1)
        end = int(right)
    except ValueError:
        return ("invalid", None, None)
    if end >= total_size:
        end = total_size - 1
    if start > end:
        return ("invalid", None, None)
    return ("valid", start, end)


# ---- End FFmpeg helpers ----


def _required_token():
    """Return the configured web access token or raise if unset."""
    return WEB_API_TOKEN


def verify_web_token(provided: str) -> bool:
    """Constant-time compare the provided Bearer token against AGNES_API_TOKEN.

    If AGNES_API_TOKEN is empty, all API requests are rejected.
    """
    expected = _required_token()
    if not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def get_bearer_token(headers) -> str:
    """Extract the Bearer token from HTTP headers."""
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return ""


def cfg():
    try:
        return json.loads(CFG.read_text())
    except Exception:
        return {"token": ""}


def savecfg(c):
    CFG.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    os.chmod(CFG, 0o600)


# Exception categories raised/caught for upstream API calls.
# Each carries a sanitized, human-readable message safe for frontend display.
UPSTREAM_ERROR_CATEGORIES = (
    "http_error",     # HTTP non-2xx; message includes the status code only
    "timeout",        # request exceeded the deadline
    "network",        # connection/DNS-level failure
    "business",       # upstream returned 2xx but payload rejected our request
)


def _sanitize_call_error(e: Exception, timeout: int) -> str:
    """Return a short, sanitized description of an upstream call failure.

    Never includes the API key, bearer token, Authorization header value, or
    URL query parameters.  Only stable, low-sensitivity identifiers such as
    the HTTP status code are surfaced.
    """
    if isinstance(e, urllib.error.HTTPError):
        return "http_error: HTTP %s" % e.code
    if isinstance(e, urllib.error.URLError):
        reason = getattr(e, "reason", None)
        if isinstance(reason, socket.timeout):
            return "timeout: request exceeded %ss deadline" % timeout
        # Surface only the exception class and integer errno. Never echo the
        # underlying reason, which may contain URLs, paths, or request data.
        if isinstance(reason, BaseException):
            name = type(reason).__name__
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
                name = "OSError"
            code = getattr(reason, "errno", None)
            if isinstance(code, int) and not isinstance(code, bool):
                return "network: upstream connection failed (%s, errno=%s)" % (name, code)
            return "network: upstream connection failed (%s)" % name
        return "network: upstream connection failed"
    if isinstance(e, socket.timeout):
        return "timeout: request exceeded %ss deadline" % timeout
    if isinstance(e, RuntimeError):
        # Propagate our own structured RuntimeError messages unchanged.
        return str(e)
    # Last-resort fallback: do not echo the raw exception (could embed URLs
    # with query strings); use a generic network label.
    return "network: upstream request failed"


class UpstreamHTTPError(RuntimeError):
    """Sanitized HTTP failure with safe retry metadata (never response body)."""
    def __init__(self, message, status_code, retry_after_seconds=None):
        super().__init__(message)
        self.status_code = int(status_code)
        self.retry_after_seconds = retry_after_seconds


def _parse_retry_after(value, now=None):
    """Parse Retry-After seconds or HTTP-date; return bounded seconds or None."""
    if value is None:
        return None
    now = time.time() if now is None else float(now)
    raw = str(value).strip()
    try:
        seconds = max(0, int(raw))
    except (TypeError, ValueError):
        try:
            dt = parsedate_to_datetime(raw)
            seconds = max(0, int(dt.timestamp() - now))
        except Exception:
            return None
    return min(seconds, 86400)


def video_create_interval_seconds():
    """Global minimum interval between video-create attempts; default 60s."""
    try:
        value = int(os.environ.get("AGNES_VIDEO_CREATE_INTERVAL_SECONDS", "60"))
    except (TypeError, ValueError):
        value = 60
    return max(1, min(value, 86400))


def call(method, url, token, body=None, timeout=90):
    """Call the upstream Agnes API. Raises RuntimeError on any failure.

    The RuntimeError message is a sanitized, category-prefixed string chosen
    from UPSTREAM_ERROR_CATEGORIES so callers (and the frontend) can distinguish
    HTTP errors, timeouts, and network failures without leaking credentials or
    URL query parameters.
    """
    raw = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url,
        data=raw,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            data = json.loads(b.decode()) if b else {}
            # 2xx but the upstream business payload signals a rejection
            # (e.g. 402/quota surfaced inside a 200, or a body-level error
            # flag).  We only treat an explicit, non-empty "error" field as a
            # business failure; never echo its text into the exception.
            if isinstance(data, dict) and data.get("error") and not data.get("video_id"):
                raise RuntimeError("business: upstream rejected request (no details)")
            return r.status, data
    except urllib.error.HTTPError as e:
        retry_after = _parse_retry_after(
            e.headers.get("Retry-After") if e.headers else None)
        raise UpstreamHTTPError(
            _sanitize_call_error(e, timeout), e.code, retry_after) from None
    except RuntimeError:
        # Our own business failure above: re-raise as-is.
        raise
    except socket.timeout:
        raise RuntimeError("timeout: request exceeded %ss deadline" % timeout)
    except Exception as e:
        raise RuntimeError(_sanitize_call_error(e, timeout))


def _mp4_range_plan(range_header, total_size):
    """Shared single-Range plan for local MP4 serving.

    Returns ("full"|"partial"|"unsatisfiable", start, end). Malformed or
    unsupported Range syntax is ignored as a full 200; syntactically valid
    but unsatisfiable ranges return 416. This is local to /api/download and
    /api/jobs/<jid>/proxy, and does not alter parse_range_header.
    """
    if not range_header:
        return ("full", None, None)
    parts = range_header.split(",", 1)
    if len(parts) != 1 or not parts[0].startswith("bytes="):
        return ("full", None, None)
    spec = parts[0][6:]
    if "-" not in spec or spec.count("-") != 1:
        return ("full", None, None)
    left, right = spec.split("-", 1)
    if left == "" and right == "":
        return ("full", None, None)
    if left == "":
        if not right.isdigit():
            return ("full", None, None)
        suffix = int(right)
        if suffix == 0:
            return ("unsatisfiable", None, None)
        start = max(0, total_size - suffix)
        return ("partial", start, total_size - 1)
    if not left.isdigit():
        return ("full", None, None)
    start = int(left)
    if start >= total_size:
        return ("unsatisfiable", None, None)
    if right == "":
        return ("partial", start, total_size - 1)
    if not right.isdigit():
        return ("full", None, None)
    end = int(right)
    if end >= total_size:
        end = total_size - 1
    if start > end:
        return ("unsatisfiable", None, None)
    return ("partial", start, end)


# ---------------------------------------------------------------------------
# Short-lived signed playback URL support (GET /api/download/ only)
# ---------------------------------------------------------------------------

def _play_secret() -> str:
    """Return the independent playback signing secret if configured.

    Intentionally separate from AGNES_API_TOKEN so a long-lived web token
    can never be reused as a signed-URL credential.
    """
    return PLAY_SECRET


# Whitelist of Content-Disposition modes bindable into a signed URL.
# The client cannot override response headers: the disposition value is
# part of the HMAC payload, and only these two strings are ever accepted.
PLAY_DISPOSITIONS = ("inline", "attachment")


def _issue_play_sig(basename: str, exp: int, purpose: str = "play", method: str = "GET",
                    disposition: str = "inline") -> str:
    """HMAC-SHA256 signed playback capability (base64url, no padding).

    Payload (strict, single-line, canonical, 5 fields):
        purpose|basename|method|exp|disposition

    Binds basename, purpose, method, disposition and a short expiry; no
    long-lived Bearer token is ever embedded in the URL.
    """
    secret = _play_secret()
    if not secret:
        raise RuntimeError("AGNES_PLAY_SECRET is not configured")
    if disposition not in PLAY_DISPOSITIONS:
        raise ValueError("disposition must be one of %s" % (PLAY_DISPOSITIONS,))
    payload = "|".join([purpose, basename, method, str(exp), disposition]).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")


def _verify_play_signature(basename: str, purpose: str, method: str, exp_str: str,
                           sig: str, disposition: str = "") -> tuple:
    """Validate a short-lived playback signature.

    Returns (True, None, disposition_used) on success, or
    (False, reason, "inline") on failure where reason is one of:
      "secret_unset" - AGNES_PLAY_SECRET not configured (fail closed)
      "missing"      - any required parameter absent
      "malformed"    - exp is not an integer, or disposition is not
                       whitelisted (inline/attachment)
      "expired"      - exp < now
      "invalid"      - HMAC mismatch (covers all tampered fields)

    Backwards compatibility: pre-disposition ("legacy") 4-field signatures
    (purpose|basename|method|exp) still verify and are treated as
    disposition="inline", so in-flight player links keep working.
    """
    secret = _play_secret()
    if not secret:
        return (False, "secret_unset", "inline")
    disp = disposition if disposition else "inline"
    if disp not in PLAY_DISPOSITIONS:
        # Unknown disposition is rejected up front; the issuer never signs
        # non-whitelisted values, so this also blocks header override.
        return (False, "malformed", "inline")
    if not basename or not purpose or not method or not exp_str or not sig:
        return (False, "missing", "inline")
    try:
        exp_int = int(exp_str)
    except (TypeError, ValueError):
        return (False, "malformed", "inline")
    if exp_int < int(time.time()):
        return (False, "expired", "inline")
    key = secret.encode("utf-8")
    payload5 = ("%s|%s|%s|%d|%s" % (purpose, basename, method, exp_int, disp)).encode("utf-8")
    expected5 = base64.urlsafe_b64encode(
        hmac.new(key, payload5, hashlib.sha256).digest()).rstrip(b"=").decode("ascii")
    if hmac.compare_digest(expected5, sig):
        return (True, None, disp)
    # Legacy 4-field signature (issued before disposition was added):
    # verifies only with the inline semantics it was originally bound to.
    payload4 = ("%s|%s|%s|%d" % (purpose, basename, method, exp_int)).encode("utf-8")
    expected4 = base64.urlsafe_b64encode(
        hmac.new(key, payload4, hashlib.sha256).digest()).rstrip(b"=").decode("ascii")
    # Legacy signatures are valid only for inline requests. Reject an
    # explicit attachment request: that disposition was never signed.
    if disp == "inline" and hmac.compare_digest(expected4, sig):
        return (True, None, "inline")
    return (False, "invalid", "inline")


# Characters that must never reach a response header value.  This is the
# full Unicode "Cc" control block used in HTTP header hardening:
#   U+0000–U+001F  (C0, incl. \r \n \0  → CRLF/NUL response-splitting)
#   U+007F–U+009F  (DEL + C1, incl. the 8-bit control/escape range)
# Ordinary printable Unicode (incl. CJK and legal punctuation) is preserved.
_HEADER_FORBIDDEN = set(
    chr(c) for c in list(range(0x00, 0x20)) + list(range(0x7f, 0xa0))
)

# Path separators on both POSIX and Windows.  A backslash must be treated
# exactly like "/" so a directory prefix (C:\fake\folder\...) can never leak
# into the header.
_PATH_SEPARATORS = ("/", "\\")


def _sanitize_filename_component(name: str) -> str:
    """Reduce *name* to a single safe path component for a header value.

    - Split on every path separator ("/" and "\\") and keep only the final
      segment, so no directory prefix (POSIX, Windows, or mixed) survives.
    - Remove any remaining path-separator characters (defence-in-depth).
    - Drop a leading "." so relative path tricks (., .., .hidden) are removed.
    - Remove C0/C1 control chars (U+0000–U+001F, U+007F–U+009F), the CRLF/NUL
      header-injection vectors.
    - Collapse runs of whitespace to a single space and trim.
    - Fall back to a fixed safe default when nothing usable remains.
    """
    # Last segment across every separator; backslashes can't appear in a
    # POSIX basename, but we normalize them so Windows-style names behave.
    for sep in _PATH_SEPARATORS:
        name = name.replace(sep, "/")
    base = name.rsplit("/", 1)[-1]
    base = base.lstrip(".")
    cleaned = "".join(ch for ch in base if ch not in _HEADER_FORBIDDEN)
    # Belt-and-braces: ensure no separator char survived into the segment.
    cleaned = cleaned.replace("/", "").replace("\\", "")
    # Collapse internal whitespace runs to a single space and trim.
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = "video.mp4"
    return cleaned


def _safe_content_disposition(filename: str, mode: str) -> str:
    """Build a Content-Disposition header value safe for header injection.

    Produces the RFC 6266 two-part form::

        <mode>; filename="<ascii-fallback>"; filename*=UTF-8''<pct-encoded>

    where:
      * <ascii-fallback> is the sanitized name with any non-ASCII byte
        dropped, giving a usable fallback for clients that ignore
        filename* (and guaranteed control-char free);
      * <pct-encoded> is the percent-encoding of the sanitized name's UTF-8
        bytes (RFC 5987), NOT quote-plus (spaces stay %20, never +).

    The same generator serves both "inline" and "attachment" so the two
    cannot diverge.  Only the sanitized basename is ever embedded; the raw
    user-supplied filename never reaches the header unprocessed.
    """
    if mode not in PLAY_DISPOSITIONS:
        mode = "inline"
    safe = _sanitize_filename_component(filename)

    # ASCII fallback: keep only safe printable ASCII (letters/digits and a
    # small punctuation set), dropping non-ASCII (incl. CJK) plus the
    # double-quote and backslash so the fallback is always header-safe.
    ascii_fallback = "".join(
        ch for ch in safe
        if 0x20 < ord(ch) < 0x7f and ch not in '"\\'
    ).strip()
    if not ascii_fallback:
        ascii_fallback = "video.mp4"

    # RFC 5987 / 3986 percent-encoding of UTF-8 bytes; unreserved chars kept
    # as-is, everything else upper-hex percent-encoded (space -> %20).
    unreserved = set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz"
        "0123456789"
        "-._~"
    )
    enc_parts = []
    for byte in safe.encode("utf-8"):
        ch = chr(byte)
        if ch in unreserved:
            enc_parts.append(ch)
        else:
            enc_parts.append("%%%02X" % byte)
    pct = "".join(enc_parts)

    return '%s; filename="%s"; filename*=UTF-8\'\'%s' % (mode, ascii_fallback, pct)


def jobs_load():
    try:
        return json.loads((DATA / "jobs.json").read_text())
    except Exception:
        return {}


def jobs_save(j):
    """Atomically persist jobs dict. Uses tmp+rename to avoid corruption."""
    tmp = DATA / "jobs.json.tmp"
    tmp.write_text(json.dumps(j, ensure_ascii=False, indent=2))
    os.chmod(tmp, 0o600)
    tmp.rename(DATA / "jobs.json")


def jobs_save_locked(j):
    """Thread-safe atomic jobs write."""
    with _jobs_lock:
        jobs_save(j)


def _video_scheduler_state_path():
    return DATA / "video_create_scheduler.json"


def _video_scheduler_state_load():
    try:
        value = json.loads(_video_scheduler_state_path().read_text())
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _video_scheduler_state_save(value):
    path = _video_scheduler_state_path()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _p4_bridge():
    global _p4_bridge_instance
    if _p4_bridge_instance is None:
        def convert_error(exc):
            if isinstance(exc, UpstreamHTTPError):
                return TransportHTTPError(exc.status_code, str(exc), exc.retry_after_seconds)
            return None
        _p4_bridge_instance = ProductionBridge(
            data_dir=DATA, web_secret=WEB_API_TOKEN,
            config_getter=cfg, token_getter=lambda: cfg().get("token", ""),
            jobs_lock=_jobs_lock, jobs_load=jobs_load, jobs_save=jobs_save,
            job_record=_job_record, call_transport=call,
            transport_error_factory=convert_error,
            allowed_download_hosts=ALLOWED_DOWNLOAD_HOSTS,
            create_interval_seconds=video_create_interval_seconds,
            scheduler_state_load=_video_scheduler_state_load,
            scheduler_state_save=_video_scheduler_state_save,
            create_lock=_video_create_lock)
    return _p4_bridge_instance


def _p4_execution_loop():
    while not _p4_execution_stop.is_set():
        try:
            processed = _p4_bridge().once()
        except Exception:
            processed = False
        if processed:
            continue
        _p4_execution_wake.wait(2.0)
        _p4_execution_wake.clear()


def start_video_execution_v2_worker():
    """Start the P4 worker; both global canary and per-project approval gate creates."""
    global _p4_execution_thread
    if _p4_execution_thread and _p4_execution_thread.is_alive():
        _p4_execution_wake.set()
        return
    try:
        _p4_bridge().recover()
    except Exception:
        pass
    _p4_execution_stop.clear()
    _p4_execution_thread = threading.Thread(
        target=_p4_execution_loop, name="agnes-video-p4-execution", daemon=True)
    _p4_execution_thread.start()


def _video_segment_error_state(segment, message, state):
    segment["status"] = state
    segment["error"] = str(message)[:240]
    segment.pop("next_create_at", None)


def _video_parent_update(parent_id, segment_index, updater):
    """Atomically update one persisted parent segment and return a copy."""
    with _jobs_lock:
        jobs = jobs_load()
        parent = jobs.get(parent_id)
        if not isinstance(parent, dict) or not parent.get("long"):
            return None
        segment = next((x for x in parent.get("segments", [])
                        if int(x.get("index", -1)) == int(segment_index)), None)
        if segment is None:
            return None
        updater(parent, segment)
        parent["updated_at"] = int(time.time())
        jobs[parent_id] = parent
        jobs_save(jobs)
        return copy.deepcopy(parent)


def _video_scheduler_due_job(now=None):
    """Return the earliest due segment across all long-video tasks."""
    now = time.time() if now is None else float(now)
    with _jobs_lock:
        jobs = jobs_load()
        candidates = []
        for parent_id, parent in jobs.items():
            if not isinstance(parent, dict) or not parent.get("long"):
                continue
            if (parent.get("execution_v2") or {}).get("engine") == "p4":
                continue
            # A terminal parent must never submit leftover pending segments.
            # Manual retry explicitly moves the parent back to processing.
            if parent.get("status") in ("failed", "cancelled"):
                continue
            segments = parent.get("segments", [])
            for segment in segments:
                if segment.get("video_id"):
                    continue
                if segment.get("status") not in ("pending_creation", "retry_wait"):
                    continue
                index = int(segment.get("index", 0))
                if (parent.get("director_quality_enabled")
                        and int(parent.get("director_quality_mode") or 0) >= 2
                        and phase3_gate.segment_gate(parent, index) != "allow"):
                    continue
                if (parent.get("continuity") or {}).get("enabled") and index > 0:
                    previous = next((x for x in segments
                                     if int(x.get("index", -1)) == index - 1), None)
                    # Director-mode jobs are submitted sequentially. A later
                    # shot is not sent until its predecessor has a final video.
                    if not previous or previous.get("status") != "succeeded":
                        continue
                due = float(segment.get("next_create_at") or 0)
                if due <= now:
                    candidates.append((due, int(parent.get("created_at") or 0),
                                       int(segment.get("index", 0)), parent_id))
        if not candidates:
            return None
        _, _, index, parent_id = min(candidates)
        return parent_id, index


def _video_status_due_job(now=None):
    """Return one due active segment for server-side polling, without requiring a browser."""
    now = time.time() if now is None else float(now)
    with _jobs_lock:
        jobs = jobs_load()
        candidates = []
        for parent_id, parent in jobs.items():
            if not isinstance(parent, dict) or not parent.get("long"):
                continue
            if (parent.get("execution_v2") or {}).get("engine") == "p4":
                continue
            for segment in parent.get("segments", []):
                if not segment.get("video_id") or segment.get("status") not in ("queued", "processing"):
                    continue
                due = float(segment.get("next_poll_at") or 0)
                if due <= now:
                    candidates.append((due, int(parent.get("created_at") or 0),
                                       int(segment.get("index", 0)), parent_id))
        if not candidates:
            return None
        _, _, index, parent_id = min(candidates)
        return parent_id, index


def _video_status_poller_once(now=None):
    """Poll one due long-video segment in the background; never creates a video."""
    global _video_status_poller_last_at
    now = time.time() if now is None else float(now)
    if now - float(_video_status_poller_last_at or 0) < _video_status_poller_min_interval:
        return False
    if not _video_poll_lock.acquire(False):
        return False
    try:
        candidate = _video_status_due_job(now)
        if not candidate:
            return False
        parent_id, segment_index = candidate
        parent = jobs_load().get(parent_id)
        if not isinstance(parent, dict):
            return False
        segment = next((x for x in parent.get("segments", [])
                        if int(x.get("index", -1)) == int(segment_index)), None)
        if not segment or not segment.get("video_id"):
            return False
        token = cfg().get("token", "")
        if not token:
            return False
        _video_status_poller_last_at = now
        model = parent.get("model") or "agnes-video-2.5-flash"
        local_segments = copy.deepcopy(parent.get("segments", []))
        local_segment = next((x for x in local_segments
                              if int(x.get("index", -1)) == int(segment_index)), None)
        try:
            _, live = call(
                "GET", "https://apihub.agnes-ai.cn/agnesapi?video_id=" +
                quote(str(segment["video_id"])) + "&model_name=" + quote(model), token, timeout=30)
            safe_live = {k: v for k, v in live.items()
                         if k in ("status", "progress", "url", "message", "error_code")}
            updated = normalize(local_segment, safe_live)
            for key in ("status", "progress", "url", "message", "error_code"):
                if key in updated:
                    local_segment[key] = updated[key]
            if local_segment.get("url"):
                local_segment["video_url"] = local_segment["url"]
            local_segment["poll_attempts"] = int(local_segment.get("poll_attempts", 0)) + 1
            if local_segment.get("status") in ("queued", "processing"):
                delay = min(10 * (2 ** min(local_segment["poll_attempts"] - 1, 3)), 60)
                local_segment["next_poll_at"] = int(now + delay)
                local_segment.pop("last_poll_error", None)
            else:
                local_segment.pop("next_poll_at", None)
                local_segment.pop("last_poll_error", None)
        except Exception:
            local_segment["poll_attempts"] = int(local_segment.get("poll_attempts", 0)) + 1
            delay = min(10 * (2 ** min(local_segment["poll_attempts"] - 1, 3)), 60)
            local_segment["next_poll_at"] = int(now + delay)
            local_segment["last_poll_error"] = "后台状态查询暂时失败，将自动重试"
        _persist_long_video_poll_updates(parent_id, parent, local_segments, {segment_index})
        return True
    finally:
        _video_poll_lock.release()


def _video_status_poller_loop():
    while not _video_status_poller_stop.is_set():
        try:
            processed = _video_status_poller_once()
        except Exception:
            processed = False
        if processed:
            continue
        _video_status_poller_wake.wait(2.0)
        _video_status_poller_wake.clear()


def start_video_status_poller():
    """Start independent status polling so long-video chaining survives closed tabs."""
    global _video_status_poller_thread
    if _video_status_poller_thread and _video_status_poller_thread.is_alive():
        return
    _video_status_poller_stop.clear()
    _video_status_poller_thread = threading.Thread(
        target=_video_status_poller_loop, name="agnes-video-status-poller", daemon=True)
    _video_status_poller_thread.start()
    _video_status_poller_wake.set()


def _video_parent_and_child_created(parent_id, segment_index, video_id, model, continuity_public_asset=None):
    """Persist parent segment video_id and child lookup record in one jobs write."""
    with _jobs_lock:
        jobs = jobs_load()
        parent = jobs.get(parent_id)
        if not isinstance(parent, dict) or not parent.get("long"):
            return False
        segment = next((x for x in parent.get("segments", [])
                        if int(x.get("index", -1)) == int(segment_index)), None)
        if segment is None:
            return False
        if segment.get("video_id") and segment.get("video_id") != video_id:
            return False
        segment["video_id"] = video_id
        segment["status"] = "queued"
        segment["progress"] = 0
        segment["error"] = None
        segment["created_at"] = int(time.time())
        if isinstance(continuity_public_asset, dict):
            segment["continuity_public_asset"] = copy.deepcopy(continuity_public_asset)
        segment.pop("next_create_at", None)
        parent["updated_at"] = int(time.time())
        jobs[parent_id] = parent
        child = _job_record(
            video_id, model, parent.get("prompt", ""), None, video_id, None,
            {"target_seconds": parent.get("total_seconds"),
             "segment_index": segment_index,
             "segment_seconds": parent.get("segment_seconds"),
             "parent_id": parent_id})
        child.update({k: v for k, v in segment.items()
                      if k in ("status", "progress", "url", "video_url", "error")})
        jobs[video_id] = child
        jobs_save(jobs)
        return True


def _video_create_scheduler_once(now=None):
    """Process at most one due create request. Designed for deterministic tests."""
    now = time.time() if now is None else float(now)
    if not _video_create_lock.acquire(False):
        return False
    try:
        candidate = _video_scheduler_due_job(now)
        if not candidate:
            return False
        parent_id, segment_index = candidate
        parent_snapshot = jobs_load().get(parent_id) or {}
        if (parent_snapshot.get("director_quality_enabled")
                and int(parent_snapshot.get("director_quality_mode") or 0) >= 2
                and phase3_gate.segment_gate(parent_snapshot, segment_index) != "allow"):
            return False
        continuity_first_frame = None
        continuity_last_frame = None
        continuity_metadata = None
        continuity_public_asset = None
        continuity_enabled = bool((parent_snapshot.get("continuity") or {}).get("enabled"))
        keyframe_sequence = list(parent_snapshot.get("keyframe_sequence") or [])
        if continuity_enabled and keyframe_sequence:
            try:
                if len(keyframe_sequence) != int(parent_snapshot.get("num_segments") or 0) + 1:
                    raise video_continuity.ContinuityFrameError("预设关键帧数量与分段数不匹配")
                continuity_first_frame = keyframe_sequence[segment_index]
                continuity_last_frame = keyframe_sequence[segment_index + 1]
                _video_parent_update(parent_id, segment_index, lambda _p, seg: seg.update({
                    "continuity_mode": "dual_keyframe",
                    "start_keyframe_id": "K%d" % segment_index,
                    "end_keyframe_id": "K%d" % (segment_index + 1)}))
            except Exception as exc:
                safe_error = str(exc)[:240]
                _video_parent_update(parent_id, segment_index,
                    lambda _p, seg: _video_segment_error_state(
                        seg, "continuity_review: " + safe_error, "needs_review"))
                return True
        elif continuity_enabled and segment_index > 0:
            previous_index = segment_index - 1
            previous = next((x for x in parent_snapshot.get("segments", [])
                             if int(x.get("index", -1)) == previous_index), None)
            try:
                if not previous or previous.get("status") != "succeeded":
                    return False
                continuity_metadata = video_continuity.prepare_end_frame(
                    DATA, OUT, parent_id, previous_index, previous, download_segment_limited)
                saved_parent = _video_parent_update(
                    parent_id, previous_index,
                    lambda _p, seg: seg.update({"end_frame_reference": continuity_metadata}))
                if not saved_parent:
                    raise video_continuity.ContinuityFrameError("无法保存上一段的连续性参考帧")
                continuity_first_frame, continuity_public_asset = video_continuity.publish_end_frame_url(
                    DATA, parent_id, previous_index, continuity_metadata)
                _video_parent_update(parent_id, segment_index, lambda _p, seg: seg.update({
                    "continuity_source_segment_index": previous_index,
                    "continuity_frame_sha256": continuity_metadata["sha256"],
                    "continuity_mode": "keyframe"}))
            except Exception as exc:
                safe_error = (str(exc)[:240] if isinstance(exc, video_continuity.ContinuityFrameError)
                              else "上一段末帧准备失败，已停止自动提交以避免无连续性生成")
                _video_parent_update(parent_id, segment_index,
                    lambda _p, seg: _video_segment_error_state(
                        seg, "continuity_review: " + safe_error, "needs_review"))
                return True

        scheduler_state = _video_scheduler_state_load()
        last_attempt = float(scheduler_state.get("last_create_attempt_at") or 0)
        allowed_at = last_attempt + video_create_interval_seconds()
        if now < allowed_at:
            return False

        token = cfg().get("token", "")
        if not token:
            _video_parent_update(parent_id, segment_index,
                lambda _p, seg: _video_segment_error_state(
                    seg, "missing_upstream_token: 请先配置上游 API Key", "failed"))
            return True

        # Persist the global throttle before marking the segment in-flight. If
        # the process dies between these writes, only a safe cooldown is lost;
        # the still-pending segment is not mistaken for a submitted request.
        scheduler_state["last_create_attempt_at"] = now
        _video_scheduler_state_save(scheduler_state)

        attempt_record = {}
        def mark_creating(parent, segment):
            if segment.get("video_id") or segment.get("status") not in ("pending_creation", "retry_wait"):
                return
            segment["status"] = "creating"
            segment["create_attempts"] = int(segment.get("create_attempts", 0)) + 1
            segment["auto_create_attempts"] = int(segment.get("auto_create_attempts", 0)) + 1
            segment["last_create_attempt_at"] = int(now)
            segment.pop("next_create_at", None)
            segment["error"] = None
            attempt_record.update(copy.deepcopy(segment))
        parent = _video_parent_update(parent_id, segment_index, mark_creating)
        if not parent or not attempt_record:
            return False

        num_segments = int(parent.get("num_segments") or len(parent.get("segments", [])))
        try:
            saved_plan = parent.get("storyboard")
            prompts = (storyboard_director.build_segment_prompts(saved_plan)
                       if saved_plan else build_segment_prompts(parent.get("prompt", ""), num_segments))
            if len(prompts) != num_segments:
                raise ValueError("导演分镜数量与任务分段数量不一致")
            model = parent.get("model") or "agnes-video-2.5-flash"
            spatial_plan = parent.get("spatial_plan")
            if spatial_plan:
                prompts = [video_spatial_plan.append_segment_prompt(p, spatial_plan, i)
                           for i, p in enumerate(prompts)]
            seed = attempt_record.get("seed")
            if seed is None:
                seed = video_spatial_plan.segment_seed(
                    video_spatial_plan.stable_seed(parent.get("prompt", ""), parent_id, parent.get("seed")),
                    segment_index)
            request_parent = dict(parent)
            request_parent["seed"] = seed
            body = character_consistency.build_body(
                DATA, request_parent, prompts[segment_index],
                first_frame=continuity_first_frame, last_frame=continuity_last_frame)
            repair_suffix = str(attempt_record.get("auto_repair_prompt_suffix") or "").strip()
            if repair_suffix:
                body["prompt"] = str(body.get("prompt") or "") + "\\n" + repair_suffix
            if continuity_first_frame:
                body["prompt"] = (body["prompt"] + "\n本镜头必须从提供的上一镜头末帧自然延续；"
                                  "保持人物、服装、道具、空间位置与运动方向一致，"
                                  "不要重置场景或突然改变人物身份。")
            _, response = call("POST", "https://apihub.agnes-ai.cn/v1/videos", token, body)
            video_id = response.get("video_id") if isinstance(response, dict) else None
            if not video_id:
                _video_parent_update(parent_id, segment_index,
                    lambda _p, seg: _video_segment_error_state(
                        seg, "needs_review: 上游响应未返回 video_id，提交结果无法确认", "needs_review"))
                return True

            if not _video_parent_and_child_created(
                    parent_id, segment_index, video_id, model, continuity_public_asset):
                # The upstream accepted this create, so never retry it. If its
                # parent disappeared or changed unexpectedly, keep the outcome
                # visible through a dedicated orphan marker for manual review.
                orphan_path = DATA / "video_create_orphans.json"
                try:
                    try:
                        orphaned = json.loads(orphan_path.read_text())
                    except Exception:
                        orphaned = []
                    orphaned.append({"parent_id": parent_id, "segment_index": segment_index,
                                     "video_id": video_id, "created_at": int(time.time()),
                                     "status": "needs_review"})
                    tmp = orphan_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(orphaned, ensure_ascii=False, indent=2))
                    os.chmod(tmp, 0o600)
                    tmp.replace(orphan_path)
                except Exception:
                    pass
            return True
        except UpstreamHTTPError as exc:
            attempts = int(attempt_record.get("auto_create_attempts", 1))
            rate_attempts = int(attempt_record.get("rate_limit_attempts", 0))
            if exc.status_code == 429:
                rate_attempts += 1
                backoff = min(60 * (2 ** (rate_attempts - 1)), 900)
                wait_seconds = max(backoff, int(exc.retry_after_seconds or 0))
                def mark_rate_limited(_p, seg):
                    seg["rate_limit_attempts"] = rate_attempts
                    seg["last_retry_after_seconds"] = exc.retry_after_seconds
                    if attempts < VIDEO_CREATE_MAX_ATTEMPTS:
                        seg["status"] = "retry_wait"
                        seg["next_create_at"] = int(now + wait_seconds)
                        seg["error"] = "http_error: HTTP 429；将在 %d 秒后重试" % wait_seconds
                    else:
                        _video_segment_error_state(
                            seg, "http_error: HTTP 429；已达到自动重试上限", "failed")
                _video_parent_update(parent_id, segment_index, mark_rate_limited)
            elif 500 <= exc.status_code <= 599:
                _video_parent_update(parent_id, segment_index,
                    lambda _p, seg: _video_segment_error_state(
                        seg, str(exc) + "；提交结果不确定，请核对上游任务", "needs_review"))
            else:
                _video_parent_update(parent_id, segment_index,
                    lambda _p, seg: _video_segment_error_state(seg, str(exc), "failed"))
            return True
        except Exception as exc:
            # Timeouts, network resets and business responses without an ID can
            # happen after upstream acceptance. Never blindly create duplicates.
            _video_parent_update(parent_id, segment_index,
                lambda _p, seg: _video_segment_error_state(
                    seg, "needs_review: %s；为避免重复扣费已暂停自动重试" % str(exc), "needs_review"))
            return True
    finally:
        _video_create_lock.release()


def _video_scheduler_recover_interrupted():
    """Mark in-flight creates ambiguous after a process restart; never replay."""
    changed = False
    with _jobs_lock:
        jobs = jobs_load()
        for parent in jobs.values():
            if not isinstance(parent, dict) or not parent.get("long"):
                continue
            if (parent.get("execution_v2") or {}).get("engine") == "p4":
                continue
            for segment in parent.get("segments", []):
                if segment.get("status") == "creating" and not segment.get("video_id"):
                    _video_segment_error_state(
                        segment,
                        "needs_review: 服务中断前提交结果不确定，需核对后再决定是否重试",
                        "needs_review")
                    changed = True
        if changed:
            jobs_save(jobs)
    return changed


def _video_create_scheduler_loop():
    while not _video_scheduler_stop.is_set():
        try:
            processed = _video_create_scheduler_once()
        except Exception:
            processed = False
        if processed:
            continue
        _video_scheduler_wake.wait(2.0)
        _video_scheduler_wake.clear()


def start_video_create_scheduler():
    """Recover persisted queue and start the single global create worker."""
    global _video_scheduler_thread
    if _video_scheduler_thread and _video_scheduler_thread.is_alive():
        return
    _video_scheduler_recover_interrupted()
    _video_scheduler_stop.clear()
    _video_scheduler_thread = threading.Thread(
        target=_video_create_scheduler_loop,
        name="agnes-video-create-queue", daemon=True)
    _video_scheduler_thread.start()


def _consistency_parent_save(parent_id, updater):
    with _jobs_lock:
        jobs = jobs_load()
        parent = jobs.get(parent_id)
        if not isinstance(parent, dict) or not parent.get("long"):
            return None
        updater(parent)
        parent["updated_at"] = int(time.time())
        jobs[parent_id] = parent
        jobs_save(jobs)
        return copy.deepcopy(parent)


def _consistency_next_queued_parent():
    with _jobs_lock:
        jobs = jobs_load()
        rows = [(int((j.get("consistency_check") or {}).get("created_at") or 0), jid)
                for jid, j in jobs.items() if isinstance(j, dict) and j.get("long")
                and (j.get("execution_v2") or {}).get("engine") != "p4"
                and (j.get("consistency_check") or {}).get("status") == "queued"]
    return min(rows)[1] if rows else None


def _consistency_process_parent(parent_id):
    jobs = jobs_load()
    parent = jobs.get(parent_id)
    if not isinstance(parent, dict):
        return
    check = parent.get("consistency_check") or {}
    characters = parent.get("characters") or []
    token = cfg().get("token", "")
    if not characters or not token:
        _consistency_parent_save(parent_id, lambda p: p.update({
            "consistency_check": {**(p.get("consistency_check") or {}), "status": "review",
                "error": "缺少人物档案或上游 API Key", "human_review_required": True,
                "finished_at": int(time.time())}}))
        return
    succeeded = [x for x in parent.get("segments", [])
                 if x.get("status") == "succeeded" and (x.get("url") or x.get("video_url"))]
    def mark_running(p):
        c = p.get("consistency_check") or {}
        c.update({"status": "running", "started_at": c.get("started_at") or int(time.time()),
                  "model": character_consistency_review.VISION_MODEL})
        p["consistency_check"] = c
    _consistency_parent_save(parent_id, mark_running)
    for seg in succeeded:
        index = int(seg.get("index", -1))
        if index < 0:
            continue
        latest = jobs_load().get(parent_id) or {}
        current_check = latest.get("consistency_check") or {}
        existing = (current_check.get("segments") or {}).get(str(index)) or {}
        if existing.get("status") in ("pass", "fail", "review") and existing.get("checked_at"):
            continue
        def mark_checking(p):
            c = p.get("consistency_check") or {}
            rows = c.setdefault("segments", {})
            rows[str(index)] = {"status": "checking", "started_at": int(time.time())}
            p["consistency_check"] = c
        _consistency_parent_save(parent_id, mark_checking)
        try:
            cache_dir = OUT / "segments" / parent_id
            cache_path = cache_dir / ("seg_%02d.mp4" % index)
            resolved = cache_path.resolve()
            if (not resolved.is_relative_to((OUT / "segments").resolve())
                    or cache_path.is_symlink()):
                raise ValueError("非法视频缓存路径")
            if not cache_path.is_file() or cache_path.stat().st_size <= 0:
                download = download_segment_limited(seg.get("url") or seg.get("video_url"), cache_path)
                if not download.get("ok"):
                    raise ValueError("视频片段下载失败或超过缓存上限")
            result = character_consistency_review.run_check(
                DATA, cache_path, characters, parent.get("character_reference_assets") or [], token, call)
            record = {"status": result["status"], "characters": result["characters"],
                      "summary": result["summary"], "sample_times": result["sample_times"],
                      "model": result["model"], "human_review_required": True,
                      "checked_at": int(time.time())}
        except Exception as exc:
            safe_error = (str(exc)[:300] if isinstance(exc, character_consistency_review.ConsistencyReviewError)
                          else "检测执行失败，请检查本地 FFmpeg 或视觉 API 可用性")
            record = {"status": "review", "error": safe_error,
                      "human_review_required": True, "checked_at": int(time.time())}
        def save_record(p):
            c = p.get("consistency_check") or {}
            c.setdefault("segments", {})[str(index)] = record
            c["updated_at"] = int(time.time())
            p["consistency_check"] = c
        _consistency_parent_save(parent_id, save_record)
    latest = jobs_load().get(parent_id) or {}
    latest_check = latest.get("consistency_check") or {}
    records = latest_check.get("segments") or {}
    relevant = [records.get(str(int(x.get("index", -1))), {}) for x in succeeded]
    statuses = [x.get("status") for x in relevant]
    unavailable = [int(x.get("index", -1)) for x in parent.get("segments", [])
                   if x.get("status") != "succeeded" or not (x.get("url") or x.get("video_url"))]
    if any(x == "fail" for x in statuses):
        overall = "fail"
    elif (any(x in ("review", "checking") for x in statuses)
          or len(relevant) < len(succeeded) or unavailable):
        overall = "review"
    else:
        overall = "pass"
    def finish(p):
        c = p.get("consistency_check") or {}
        c.update({"status": overall, "finished_at": int(time.time()),
                  "unavailable_segments": unavailable,
                  "human_review_required": True})
        p["consistency_check"] = c
    _consistency_parent_save(parent_id, finish)


def _consistency_recover_interrupted():
    """Do not repeat a possibly billed vision call after a process restart."""
    changed = 0
    with _jobs_lock:
        jobs = jobs_load()
        for parent in jobs.values():
            if not isinstance(parent, dict) or not parent.get("long"):
                continue
            if (parent.get("execution_v2") or {}).get("engine") == "p4":
                continue
            check = parent.get("consistency_check") or {}
            rows = check.get("segments") or {}
            for key, row in list(rows.items()):
                if isinstance(row, dict) and row.get("status") == "checking":
                    rows[key] = {"status": "review", "error":
                                 "服务在检测过程中重启，是否已完成视觉调用无法确认；请人工复核后再决定是否重新检测",
                                 "human_review_required": True, "checked_at": int(time.time())}
                    changed += 1
            if check.get("status") == "running":
                succeeded = [x for x in parent.get("segments", [])
                             if x.get("status") == "succeeded" and (x.get("url") or x.get("video_url"))]
                complete = all(str(int(x.get("index", -1))) in rows
                               and rows[str(int(x.get("index", -1)))].get("status") in ("pass", "fail", "review")
                               for x in succeeded)
                check["status"] = "review" if complete else "queued"
                check["recovered_at"] = int(time.time())
                changed += 1
            parent["consistency_check"] = check
        if changed:
            jobs_save(jobs)
    return changed


def _consistency_worker_loop():
    while not _consistency_worker_stop.is_set():
        parent_id = _consistency_next_queued_parent()
        if parent_id:
            try:
                _consistency_process_parent(parent_id)
            except Exception:
                _consistency_parent_save(parent_id, lambda p: p.update({
                    "consistency_check": {**(p.get("consistency_check") or {}),
                        "status": "review", "error": "后台检测异常中断，请人工复核",
                        "human_review_required": True, "finished_at": int(time.time())}}))
            continue
        _consistency_worker_wake.wait(2.0)
        _consistency_worker_wake.clear()


def start_character_consistency_worker():
    global _consistency_worker_thread
    if _consistency_worker_thread and _consistency_worker_thread.is_alive():
        return
    _consistency_recover_interrupted()
    _consistency_worker_stop.clear()
    _consistency_worker_thread = threading.Thread(
        target=_consistency_worker_loop, name="agnes-character-review", daemon=True)
    _consistency_worker_thread.start()
    _consistency_worker_wake.set()



def _director_quality_next_parent():
    with _jobs_lock:
        jobs = jobs_load()
        rows = [(int((j.get("director_quality") or {}).get("created_at") or 0), jid)
                for jid,j in jobs.items() if isinstance(j,dict) and j.get("long")
                and (j.get("execution_v2") or {}).get("engine") != "p4"
                and j.get("director_quality_enabled") and int(j.get("director_quality_mode") or 0) < 2
                and (j.get("director_quality") or {}).get("status") == "queued"]
    return min(rows)[1] if rows else None



DIRECTOR_AUTO_REPAIR_MAX_ATTEMPTS = 1
DIRECTOR_AUTO_REPAIR_HARD_LIMIT = 2


def _director_quality_auto_repair_limit(parent):
    """Use a bounded per-job retry budget; future jobs keep the conservative default."""
    try:
        requested = int(parent.get("director_auto_repair_max_attempts",
                                   DIRECTOR_AUTO_REPAIR_MAX_ATTEMPTS))
    except (TypeError, ValueError):
        requested = DIRECTOR_AUTO_REPAIR_MAX_ATTEMPTS
    return max(0, min(requested, DIRECTOR_AUTO_REPAIR_HARD_LIMIT))


def _director_quality_auto_repair_suffix(shot, record):
    """Build a shot-specific repair brief from storyboard state and QA evidence."""
    shot = shot if isinstance(shot, dict) else {}
    record = record if isinstance(record, dict) else {}

    def clean(value, limit=260):
        if isinstance(value, (dict, list, tuple)):
            value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        text = str("" if value is None else value)
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:limit]

    check_names = {
        "action_completion": "动作完成度", "camera_motion": "运镜",
        "composition": "景别与构图", "continuity": "人物/道具/场景连续性",
        "visual_artifacts": "画面瑕疵", "closing_state": "段尾状态",
    }
    checks = set()
    issues = []
    for issue in (record.get("issues") or [])[:8]:
        if not isinstance(issue, dict):
            continue
        check = clean(issue.get("check"), 48)
        if check:
            checks.add(check)
        observation = clean(issue.get("observation") or issue.get("message"), 360)
        rework = clean(issue.get("minimal_rework"), 260)
        times = issue.get("evidence_times") if isinstance(issue.get("evidence_times"), list) else []
        times = [round(float(x), 2) for x in times[:8]
                 if isinstance(x, (int, float)) and not isinstance(x, bool)
                 and math.isfinite(float(x)) and float(x) >= 0]
        parts = [check_names.get(check, check or "质检问题")]
        if issue.get("severity"):
            parts.append("级别=" + clean(issue.get("severity"), 24))
        if observation:
            parts.append("发现=" + observation)
        if times:
            parts.append("证据时间=" + "/".join(str(x) + "s" for x in times))
        if rework:
            parts.append("针对性修复=" + rework)
        if len(parts) > 1:
            issues.append("；".join(parts))

    actions = shot.get("action_steps") if isinstance(shot.get("action_steps"), list) else []
    steps = [clean(x, 220) for x in actions[:4] if clean(x, 220)]
    state = shot.get("state_contract") if isinstance(shot.get("state_contract"), dict) else {}
    schedule = shot.get("beat_schedule") if isinstance(shot.get("beat_schedule"), list) else []
    schedule_text = []
    for row in schedule[:4]:
        if not isinstance(row, dict):
            continue
        a, b, action = row.get("start_seconds"), row.get("end_seconds"), clean(row.get("action"), 180)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b > a and action:
            schedule_text.append("%s-%ss：%s" % (clean(a, 12), clean(b, 12), action))

    guidance = [
        "这是同一项目的局部自动返修，只重拍当前分段；保留原故事、角色身份、视觉风格、场景和既定机位，不得擅自改写其他分段。",
        "必须按原分镜动作顺序真实演出，不能用静止姿态、定格画面或镜头切换代替动作；每个主动作都要有清楚的开始、过程和可见结果。",
    ]
    if steps:
        guidance.append("本段必须完成的动作：" + "；".join("%d）%s" % (i + 1, x) for i, x in enumerate(steps)))
    framing = clean(shot.get("framing"), 180)
    movement = clean(shot.get("camera_movement"), 180)
    if framing or movement:
        guidance.append("保持原定摄影设计：" + ("景别/构图=" + framing if framing else "") +
                        ("；运镜=" + movement if movement else ""))
    if schedule_text:
        guidance.append("严格遵循原动作时间窗：" + "；".join(schedule_text) + "；不得把多个主动作挤进同一时间窗。")
    for key, label in (("character_start", "角色开场状态"), ("prop_start", "道具开场状态"),
                       ("character_end", "角色结束状态"), ("prop_end", "道具结束状态"),
                       ("cut_in_anchor", "画面切入锚点"), ("prop_cut_in_anchor", "道具切入锚点")):
        value = clean(state.get(key), 220)
        if value:
            guidance.append(label + "：" + value)
    invariants = state.get("invariants") if isinstance(state.get("invariants"), list) else []
    if invariants:
        guidance.append("必须维持的状态不变量：" + "；".join(clean(x, 150) for x in invariants[:5] if clean(x, 150)))
    transition = clean(shot.get("transition_to_next"), 220)
    if transition:
        guidance.append("本段到下一段的既定衔接：" + transition)
    if "action_completion" in checks:
        guidance.append("针对动作问题：确保人物/身体部位与目标道具发生明确、连续、可见的物理交互；道具必须真的移动或改变状态，不能只出现在画面里。")
    if "continuity" in checks:
        guidance.append("针对连续性问题：首帧严格继承上一段实际末帧；人物外观、服装、道具数量、持有者、左右位置、朝向和场景布局不得无解释变化。")
    if "composition" in checks:
        guidance.append("针对构图问题：按既定景别和角度拍摄；如分镜要求景别变化，必须通过可见、合理的摄影机运动或明确剪辑完成，不得无原因跳切。")
    if "camera_motion" in checks:
        guidance.append("针对运镜问题：只执行分镜指定的运镜；固定机位保持稳定，移动镜头则连续平滑，不要用随机摇晃代替指定运镜。")
    if "closing_state" in checks:
        guidance.append("针对段尾问题：最后一秒必须完整达到分镜 closing_state，所有人物和道具处于正确位置，并稳定保持到片段结束。")
    if "visual_artifacts" in checks:
        guidance.append("针对画面瑕疵：保持人物、肢体、服装和道具形状稳定，避免闪烁、融合、重复、凭空出现或消失。")

    if issues:
        guidance.append("上一次质检的具体失败证据（必须逐项修复，不可忽略）：" + "\n- " + "\n- ".join(issues))
    events = record.get("action_events") if isinstance(record.get("action_events"), list) else []
    missed = []
    for event in events[:12]:
        if not isinstance(event, dict) or event.get("status") == "observed":
            continue
        action = clean(event.get("action"), 180)
        if not action:
            continue
        times = event.get("evidence_times") if isinstance(event.get("evidence_times"), list) else []
        times = [round(float(x), 2) for x in times[:5]
                 if isinstance(x, (int, float)) and not isinstance(x, bool)
                 and math.isfinite(float(x)) and float(x) >= 0]
        missed.append(action + "（" + clean(event.get("status"), 24) +
                      ("；证据时间=" + "/".join(str(x) + "s" for x in times) if times else "") + "）")
    adjudication = record.get("auto_adjudication") if isinstance(record.get("auto_adjudication"), dict) else {}
    missing_actions = adjudication.get("missing_actions") if isinstance(adjudication.get("missing_actions"), list) else []
    if missed or missing_actions:
        rows = missed + [clean(x, 160) for x in missing_actions[:8] if clean(x, 160)]
        guidance.append("独立自动复核未能确认的动作：" + "；".join(dict.fromkeys(rows)) + "。必须在重拍画面中直接展示完整动作，不得假设动作发生在画外。")
    rationale = clean(adjudication.get("rationale"), 280)
    if rationale:
        guidance.append("独立复核说明：" + rationale)

    guidance.append("不得引入与本故事无关的新人物、新道具或新动作；本次修改只针对上列失败点，已经通过的角色/场景/风格特征必须保持。")
    return "\n自动返修要求（按证据定向修复）：\n" + "\n".join(guidance)[:3600]


def _director_quality_retry_has_evidence(record):
    """Require an explicit defect and evidence matching a sampled timestamp."""
    if not isinstance(record, dict): return False
    a=record.get("auto_adjudication")
    if not isinstance(a, dict) or a.get("verdict") != "retry_required": return False
    missing=a.get("missing_actions"); critical=a.get("critical_defects")
    defect=((isinstance(missing,list) and any(str(x).strip() for x in missing))
            or (isinstance(critical,list) and any(str(x).strip() for x in critical))
            or a.get("continuity")=="mismatch")
    if not defect: return False
    def times(values):
        out=[]
        for x in values if isinstance(values,list) else []:
            try: v=float(x)
            except (TypeError,ValueError): continue
            if math.isfinite(v) and v>=0: out.append(v)
        return out
    samples=times(a.get("sample_times")); evidence=times(a.get("evidence_times"))
    return bool(samples and evidence and any(abs(e-t)<=0.08 for e in evidence for t in samples))


def _director_quality_adjudication_audit(record):
    """Persist a bounded, credential-safe summary of the evidence behind a retry."""
    record = record if isinstance(record, dict) else {}
    raw = record.get("auto_adjudication")
    if not isinstance(raw, dict):
        raw = {}

    def clean_text(value, limit=240):
        if not isinstance(value, str):
            return ""
        value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
        value = re.sub(r"\s+", " ", value).strip()
        value = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{8,}", "Bearer [REDACTED]", value)
        value = re.sub(r"(?i)\b(api[_-]?key|access[_-]?token|secret)\s*[:=]\s*[^\s,;]+",
                       r"\1=[REDACTED]", value)
        return value[:limit]

    def text_list(value, limit=8, item_limit=240):
        if not isinstance(value, list):
            return []
        rows = []
        for item in value[:limit]:
            text = clean_text(item, item_limit)
            if text:
                rows.append(text)
        return rows

    def number_list(value, limit=16):
        if not isinstance(value, list):
            return []
        rows = []
        for item in value[:limit]:
            if isinstance(item, bool):
                continue
            try:
                number = float(item)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(number) and number >= 0:
                rows.append(round(number, 3))
        return sorted(set(rows))

    sample_times = number_list(raw.get("sample_times"), 16)
    evidence_times = number_list(raw.get("evidence_times"), 16)
    matched = []
    for evidence_time in evidence_times:
        if not sample_times:
            break
        sample_time = min(sample_times, key=lambda value: abs(value - evidence_time))
        delta = abs(sample_time - evidence_time)
        if delta <= 0.08:
            matched.append({"sample_time": sample_time, "evidence_time": evidence_time,
                            "delta_seconds": round(delta, 3)})

    verdict = raw.get("verdict")
    if verdict not in ("accept_with_warnings", "retry_required", "uncertain"):
        verdict = "missing_or_invalid"
    continuity = raw.get("continuity")
    if continuity not in ("consistent", "mismatch", "uncertain"):
        continuity = "unspecified"
    eligible = _director_quality_retry_has_evidence(record)
    return {
        "verdict": verdict,
        "rationale": clean_text(raw.get("rationale"), 900),
        "observed_actions": text_list(raw.get("observed_actions")),
        "missing_actions": text_list(raw.get("missing_actions")),
        "critical_defects": text_list(raw.get("critical_defects")),
        "continuity": continuity,
        "sample_times": sample_times,
        "evidence_times": evidence_times,
        "matched_timestamp_pairs": matched,
        "model": clean_text(raw.get("model"), 100),
        "retry_gate": {
            "eligible": bool(eligible),
            "required_verdict": "retry_required",
            "timestamp_tolerance_seconds": 0.08,
            "matching_pair_count": len(matched),
        },
    }


def _director_quality_auto_repair_in_parent(parent, segment_index, record):
    """Queue one bounded re-generation of a failed segment; never wait for a person."""
    segment = next((x for x in parent.get("segments", [])
                    if int(x.get("index", -1)) == int(segment_index)), None)
    if not segment or segment.get("status") != "succeeded" or not segment.get("video_id"):
        return False
    attempts = int(segment.get("auto_repair_attempts") or 0)
    retry_limit = _director_quality_auto_repair_limit(parent)
    if attempts >= retry_limit:
        return False
    shots = (parent.get("storyboard") or {}).get("shots") or []
    if not 0 <= int(segment_index) < len(shots) or not isinstance(shots[int(segment_index)], dict):
        return False
    # A prior successful clip may still exist in the private QA cache. Remove
    # only this task/segment cache so the next QA run downloads the replacement
    # URL instead of accidentally reviewing the superseded video.
    cache_root = OUT / "segments"
    cache_dir = cache_root / str(parent.get("id") or "")
    cache_file = cache_dir / ("seg_%02d.mp4" % int(segment_index))
    try:
        if cache_root.is_symlink() or cache_dir.is_symlink() or cache_file.is_symlink():
            return False
        if cache_file.exists():
            resolved_root = cache_root.resolve()
            resolved_dir = cache_dir.resolve()
            resolved_file = cache_file.resolve()
            if (not resolved_dir.is_relative_to(resolved_root)
                    or not resolved_file.is_relative_to(resolved_dir)
                    or resolved_file.name != cache_file.name
                    or not resolved_file.is_file()):
                return False
            resolved_file.unlink()
    except OSError:
        return False

    now = int(time.time())
    adjudication_audit = _director_quality_adjudication_audit(record)
    segment.setdefault("auto_repair_history", []).append({
        "attempt": attempts + 1, "superseded_video_id": segment.get("video_id"),
        "qa_status": record.get("status"), "qa_summary": str(record.get("summary") or "")[:800],
        "issues": (record.get("issues") or [])[:8],
        "auto_adjudication": adjudication_audit,
        "retry_gate": adjudication_audit["retry_gate"],
        "queued_at": now})
    segment["auto_repair_attempts"] = attempts + 1
    segment["auto_repair_prompt_suffix"] = _director_quality_auto_repair_suffix(
        shots[int(segment_index)], record)
    segment["status"] = "pending_creation"
    segment["progress"] = 0
    segment["next_create_at"] = now
    segment["auto_create_attempts"] = 0
    segment["rate_limit_attempts"] = 0
    segment["error"] = None
    for field in ("video_id", "url", "video_url", "message", "error_code",
                  "next_poll_at", "last_poll_error", "poll_attempts"):
        segment.pop(field, None)
    parent["status"] = "processing"
    parent["progress"] = int(sum(int(x.get("progress") or 0)
                                 for x in parent.get("segments", [])) /
                             max(1, len(parent.get("segments", []))))
    parent["merge_status"] = "quality_review"
    parent["merge_error"] = "第%d段正在自动返修（第%d/%d次）" % (
        int(segment_index) + 1, attempts + 1, retry_limit)
    qa = parent.setdefault("director_quality", {"schema_version": 2, "segments": {}})
    qa.setdefault("segments", {})[str(segment_index)] = {
        "status": "queued", "queued_at": now, "auto_repair_attempt": attempts + 1,
        "human_review_required": False, "delivery_blocked": True,
        "previous_review_status": record.get("status")}
    qa.update({"status": "running", "human_review_required": False,
               "delivery_blocked": True, "last_auto_repair_at": now})
    qa.pop("error", None)
    qa.pop("finished_at", None)
    parent.pop("merge_queued_at", None)
    return True


def _director_quality_save(parent_id, updater):
    with _jobs_lock:
        jobs=jobs_load(); parent=jobs.get(parent_id)
        if not isinstance(parent,dict): return None
        updater(parent); parent["updated_at"]=int(time.time()); jobs[parent_id]=parent; jobs_save(jobs)
        return copy.deepcopy(parent)



def _director_quality_recover_evidence_frames(parent_id, segment_index):
    """Rebuild the allowlisted frame index after a crash during a billed vision call."""
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        return []
    base = DATA / "director_quality_evidence"
    job_root = base / parent_id
    root = job_root / ("seg_%02d" % int(segment_index))
    try:
        if any(x.is_symlink() for x in (base, job_root, root)) or not root.is_dir():
            return []
        resolved_base = base.resolve(); resolved_job = job_root.resolve(); resolved_root = root.resolve()
        if not resolved_job.is_relative_to(resolved_base) or not resolved_root.is_relative_to(resolved_job):
            return []
        rows = []
        for path in sorted(root.glob("p*_f*_t*.jpg")):
            match = re.fullmatch(r"p(\d+)_f(\d+)_t(\d+)\.jpg", path.name)
            if not match or path.is_symlink():
                continue
            raw = path.read_bytes()
            if not raw.startswith(b"\xff\xd8\xff") or not raw or len(raw) > 512 * 1024:
                continue
            pass_index, frame_index, milliseconds = map(int, match.groups())
            rows.append({"time_seconds": round(milliseconds / 1000.0, 3),
                         "sha256": hashlib.sha256(raw).hexdigest(), "file_name": path.name,
                         "pass_index": pass_index, "frame_index": frame_index})
        return rows[:30]
    except Exception:
        return []


def _director_quality_review_only_enabled():
    """Review-only mode records an explicitly queued QA item without side effects."""
    return str(os.environ.get("AGNES_DIRECTOR_QA_REVIEW_ONLY", "")).strip().lower() in ("1", "true", "yes")


def _director_quality_review_only_target():
    """Optional exact allowlist in the form <parent_id>:<segment_index>."""
    value = str(os.environ.get("AGNES_DIRECTOR_QA_REVIEW_ONLY_TARGET", "")).strip()
    match = re.fullmatch(r"(lv_[0-9]{10,20}):(0|[1-9][0-9]{0,2})", value)
    return (match.group(1), int(match.group(2))) if match else None


def _director_quality_autonomous_cutoff():
    """Return the activation epoch; missing/invalid control fails closed."""
    configured = str(os.environ.get("AGNES_DIRECTOR_QA_AUTONOMOUS_AFTER", "")).strip()
    path = DATA / "director_qa_autonomous_after.txt"
    values = []
    if configured:
        try:
            values.append(int(configured))
        except (TypeError, ValueError):
            return None
    try:
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file():
                return None
            values.append(int(path.read_text(encoding="ascii").strip()))
    except (OSError, TypeError, ValueError):
        return None
    cutoff = max(values) if values else None
    return cutoff if cutoff is not None and cutoff > 0 else None


def _director_quality_job_in_autonomous_scope(parent):
    """Only automate QA for jobs created on/after the explicit activation epoch."""
    cutoff = _director_quality_autonomous_cutoff()
    if cutoff is None or not isinstance(parent, dict):
        return False
    try:
        created = int(parent.get("created_at") or 0)
    except (TypeError, ValueError):
        return False
    return created >= cutoff


def _director_quality_segment_cache_path(parent_id, segment, *, require_local=False):
    """Resolve an existing canonical cache or exact provider-task proxy cache."""
    output_root = OUT.resolve()
    canonical_root = OUT / "segments"
    canonical = canonical_root / str(parent_id) / ("seg_%02d.mp4" % int(segment.get("index", -1)))
    candidates = [canonical]
    video_id = str(segment.get("video_id") or "")
    source_url = str(segment.get("url") or segment.get("video_url") or "")
    parsed = urlparse(source_url)
    if (re.fullmatch(r"[A-Za-z0-9_.-]{1,180}", video_id)
            and parsed.scheme == "https"
            and parsed.path.rsplit("/", 1)[-1] == video_id + ".mp4"):
        candidates.append(OUT / "proxy" / (video_id + ".mp4"))
    for candidate in candidates:
        try:
            cursor = candidate
            unsafe_parent = False
            while cursor != OUT and cursor != cursor.parent:
                if cursor.is_symlink():
                    unsafe_parent = True
                    break
                cursor = cursor.parent
            resolved = candidate.resolve(strict=True)
            if (unsafe_parent or candidate.is_symlink() or not resolved.is_relative_to(output_root)
                    or not resolved.is_file() or resolved.stat().st_size <= 0):
                continue
            return resolved
        except OSError:
            continue
    if require_local:
        raise director_quality_review_phase3.DirectorQualityError(
            "review-only 模式只接受已存在的本地片段缓存；未发起视频下载")
    canonical_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    canonical_dir = canonical_root / str(parent_id)
    if canonical_root.is_symlink() or canonical_dir.is_symlink():
        raise director_quality_review_phase3.DirectorQualityError("片段缓存目录路径无效")
    canonical_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(canonical_dir, 0o700)
    if canonical.is_symlink() or not canonical.resolve().is_relative_to(canonical_root.resolve()):
        raise director_quality_review_phase3.DirectorQualityError("片段缓存路径越界")
    return canonical


def _director_quality_next_work():
    """Select one explicitly queued segment review or one legacy whole-job review."""
    review_only = _director_quality_review_only_enabled()
    review_target = _director_quality_review_only_target() if review_only else None
    if review_only and review_target is None:
        return None
    with _jobs_lock:
        jobs = jobs_load()
        rows = []
        for jid, parent in jobs.items():
            if not _director_quality_job_in_autonomous_scope(parent):
                continue
            if (not isinstance(parent, dict) or not parent.get("long")
                    or (parent.get("execution_v2") or {}).get("engine") == "p4"
                    or not parent.get("director_quality_enabled")):
                continue
            created = int(parent.get("created_at") or 0)
            if int(parent.get("director_quality_mode") or 0) >= 2:
                records = ((parent.get("director_quality") or {}).get("segments") or {})
                for seg in parent.get("segments", []):
                    if seg.get("status") != "succeeded":
                        continue
                    idx = int(seg.get("index", -1))
                    record = records.get(str(idx)) or {}
                    if record.get("status") != "queued":
                        continue
                    if review_only:
                        if review_target is not None and (jid, idx) != review_target:
                            continue
                    elif phase3_gate.segment_gate(parent, idx) != "allow":
                        continue
                    rows.append((created, idx, jid, "segment"))
            elif not review_only and (parent.get("director_quality") or {}).get("status") == "queued":
                rows.append((created, -1, jid, "legacy"))
    if not rows:
        return None
    _, idx, jid, kind = min(rows)
    return (kind, jid, idx) if kind == "segment" else (kind, jid, None)


def _controlled_manual_resume_enabled(parent):
    state = parent.get("controlled_manual_resume") if isinstance(parent, dict) else None
    return isinstance(state, dict) and state.get("enabled") is True and state.get("version") == 1


def _controlled_manual_queue_next(parent, completed_index, reason):
    if not _controlled_manual_resume_enabled(parent): return False
    segs = parent.get("segments") or []
    prev = next((x for x in segs if int(x.get("index", -1)) == int(completed_index)), None)
    nxt = next((x for x in segs if int(x.get("index", -1)) == int(completed_index)+1), None)
    if not prev or prev.get("status") != "succeeded" or not nxt or nxt.get("video_id"): return False
    if nxt.get("status") == "pending_manual_approval":
        now=int(time.time()); nxt.update({"status":"pending_creation", "progress":0, "error":None,
            "next_create_at":now, "auto_create_attempts":0, "rate_limit_attempts":0})
        nxt.setdefault("manual_release_history", []).append({"at":now,"reason":str(reason)[:240],
            "released_after_segment":int(completed_index)})
        parent["status"]="processing"; parent["merge_status"]="quality_review"
        parent.pop("merge_error",None); parent.pop("merge_queued_at",None)
        return True
    if nxt.get("status") in ("pending_creation", "retry_wait"):
        parent["status"]="processing"; parent["merge_status"]="quality_review"
        return True
    return False


def _director_quality_process_segment(parent_id, segment_index):
    """Review one completed segment. This function never creates or retries video."""
    parent = jobs_load().get(parent_id)
    if not _director_quality_job_in_autonomous_scope(parent):
        return
    if not isinstance(parent, dict) or int(parent.get("director_quality_mode") or 0) < 2:
        return
    if not re.fullmatch(r"lv_[0-9]{10,20}", str(parent_id)):
        return
    idx = int(segment_index)
    review_only = _director_quality_review_only_enabled()
    if review_only:
        target = _director_quality_review_only_target()
        if target is None:
            return
        current_record = (((parent.get("director_quality") or {}).get("segments") or {}).get(str(idx)) or {})
        if target is not None and target != (parent_id, idx):
            return
        if current_record.get("status") != "queued":
            return
    elif phase3_gate.segment_gate(parent, idx) != "allow":
        return
    segment = next((x for x in parent.get("segments", []) if int(x.get("index", -1)) == idx), None)
    plan = parent.get("storyboard") or {}
    shots = plan.get("shots") or []
    if not segment or segment.get("status") != "succeeded":
        return
    key = str(idx)
    claimed = {"ok": False}
    def mark_running(p):
        q = p.setdefault("director_quality", {"schema_version": 2, "segments": {}})
        q["schema_version"] = 2
        records = q.setdefault("segments", {})
        old = records.get(key) or {}
        if old.get("status") not in (None, "queued"):
            return
        records[key] = {"status": "running", "started_at": int(time.time()),
                        "human_review_required": True}
        if review_only:
            q["last_review_only_started_at"] = int(time.time())
            q["last_review_only_segment"] = idx
        else:
            q.update({"status": "running", "model": director_quality_review_phase3.VISION_MODEL,
                      "delivery_blocked": True, "human_review_required": True})
            p["merge_status"] = "quality_review"
        claimed["ok"] = True
    _director_quality_save(parent_id, mark_running)
    if not claimed["ok"]:
        return

    record = None
    try:
        if not 0 <= idx < len(shots) or not isinstance(shots[idx], dict):
            raise director_quality_review_phase3.DirectorQualityError("找不到对应导演分镜")
        shot = shots[idx]
        if not (segment.get("url") or segment.get("video_url")):
            raise director_quality_review_phase3.DirectorQualityError("已完成片段缺少可审核视频地址")
        token = cfg().get("token", "")
        if not token:
            raise director_quality_review_phase3.DirectorQualityError("缺少视觉审核凭据；未将任务视为通过")

        cache = _director_quality_segment_cache_path(parent_id, segment, require_local=review_only)
        if not cache.is_file() or cache.stat().st_size <= 0:
            dl = download_segment_limited(segment.get("url") or segment.get("video_url"), cache)
            if not isinstance(dl, dict) or not dl.get("ok"):
                raise director_quality_review_phase3.DirectorQualityError("视频片段下载失败或超过安全下载限制")

        boundary = None
        boundary_missing = idx > 0
        previous_closing = None
        if idx > 0:
            previous = next((x for x in parent.get("segments", []) if int(x.get("index", -1)) == idx - 1), None)
            metadata = (previous or {}).get("end_frame_reference") or {}
            if metadata:
                data_uri = video_continuity.load_frame_data_uri(DATA, metadata)
                boundary = base64.b64decode(data_uri.split(",", 1)[1], validate=True)
                expected = segment.get("continuity_frame_sha256")
                if expected and expected != metadata.get("sha256"):
                    raise director_quality_review_phase3.DirectorQualityError("上一段末帧与本段接力指纹不一致")
                boundary_missing = False
            if idx - 1 < len(shots):
                previous_closing = shots[idx - 1].get("closing_state")

        evidence_base = DATA / "director_quality_evidence"
        evidence_base.mkdir(parents=True, exist_ok=True, mode=0o700)
        if evidence_base.is_symlink():
            raise director_quality_review_phase3.DirectorQualityError("质检证据根目录无效")
        job_evidence = evidence_base / parent_id
        if job_evidence.is_symlink():
            raise director_quality_review_phase3.DirectorQualityError("质检任务证据目录无效")
        job_evidence.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(evidence_base, 0o700); os.chmod(job_evidence, 0o700)
        evidence_dir = job_evidence / ("seg_%02d" % idx)
        if evidence_dir.is_symlink():
            raise director_quality_review_phase3.DirectorQualityError("质检分段证据目录无效")
        controlled_resume = _controlled_manual_resume_enabled(parent)
        if review_only or controlled_resume:
            previous_record = (((parent.get("director_quality") or {}).get("segments") or {}).get(str(idx)) or {})
            used_passes = [int(x.get("pass_index")) for x in (previous_record.get("evidence_frames") or [])
                           if isinstance(x, dict) and str(x.get("pass_index", "")).isdigit()]
            base_pass = int(segment.get("auto_repair_attempts") or 0) * 10
            current_pass = max([base_pass] + used_passes) + 1
            result = director_quality_review_phase3.run_check(
                cache, shot, token, call, dense=False,
                boundary_frame_bytes=boundary, previous_closing_state=previous_closing,
                evidence_dir=evidence_dir, pass_index=current_pass,
                compact_output=controlled_resume)
            result["review_passes"] = 1
            if review_only: result["review_only"] = True
            if controlled_resume:
                result["controlled_manual_review"] = True
                result["additional_adjudication"] = False
                result["automatic_video_retry"] = False
        else:
            result = director_quality_review_phase3.run_review(
                cache, shot, token, call, boundary_frame_bytes=boundary,
                previous_closing_state=previous_closing, evidence_dir=evidence_dir,
                pass_index_offset=int(segment.get("auto_repair_attempts") or 0) * 10)
        if boundary_missing:
            result.setdefault("checks", {})["continuity"] = "uncertain"
            if result.get("status") == "pass":
                result["status"] = "uncertain"
            result["summary"] = (str(result.get("summary") or "") +
                "；缺少上一段实际末帧，跨段连续性无法验证")[:800]
            result["human_review_required"] = True
            result["delivery_blocked"] = True
            result.setdefault("evidence_manifest", {})["previous_segment_end_frame_available"] = False
        else:
            result.setdefault("evidence_manifest", {})["previous_segment_end_frame_available"] = (idx > 0)
        if result.get("status") not in ("pass", "review", "fail", "uncertain"):
            raise director_quality_review_phase3.DirectorQualityError("质检返回状态无效")
        record = {**result, "checked_at": int(time.time()), "shot_number": shot.get("shot_number", idx + 1)}
        if record.get("status") != "pass" and not review_only:
            if controlled_resume:
                record["auto_adjudication"] = {"verdict":"uncertain", "not_run":True,
                    "reason_code":"controlled_manual_resume_single_call",
                    "rationale":"本模式每段只调用一次视觉审核；非 pass 暂停，不追加裁定调用。"}
            elif record.get("execution_error") or record.get("error"):
                record["auto_adjudication"] = {
                    "verdict": "uncertain", "not_run": True,
                    "reason_code": "primary_review_execution_error",
                    "rationale": "主审核执行异常或未返回有效结论；未追加视觉调用。"}
            else:
                adjudication = director_quality_review_phase3.auto_adjudicate(
                    cache, shot, record, token, call, boundary_frame_bytes=boundary)
                if boundary_missing and adjudication.get("verdict") == "accept_with_warnings":
                    adjudication["verdict"] = "uncertain"
                    adjudication["rationale"] = (str(adjudication.get("rationale") or "") +
                        "；缺少上一段实际末帧，不能自动确认跨段连续性")[:900]
                record["auto_adjudication"] = adjudication
                if adjudication.get("verdict") == "accept_with_warnings":
                    record.update({
                        "status": "auto_pass_with_warnings",
                        "summary": (str(record.get("summary") or "") +
                            "；自动独立复核认为主要动作与连续性可接受，保留轻微警告并继续")[:1000],
                        "human_review_required": False, "delivery_blocked": False,
                        "automatically_adjudicated": True})
    except Exception as exc:
        safe = (str(exc)[:240] if isinstance(exc, director_quality_review_phase3.DirectorQualityError)
                else "视觉质检执行失败或证据文件不可用；已暂停后续自动提交")
        record = {"status": "uncertain", "error": safe,
                  "summary": safe, "checks": {k: "uncertain" for k in director_quality_review_phase3.CHECKS},
                  "frame_observations": [], "issues": [], "repair_suggestions": [],
                  "human_review_required": True, "delivery_blocked": True,
                  "checked_at": int(time.time())}

    actions = {"create": False, "merge": False}
    def save_result(p):
        q = p.setdefault("director_quality", {"schema_version": 2, "segments": {}})
        q["schema_version"] = 2
        q.setdefault("segments", {})[key] = record
        q["updated_at"] = int(time.time())
        if review_only:
            q["last_review_only_at"] = int(time.time())
            q["last_review_only_segment"] = idx
            # Keep parent and aggregate status untouched. Review evidence is not delivery approval.
            return
        controlled_resume = _controlled_manual_resume_enabled(p)
        if record.get("status") in ("pass", "auto_pass_with_warnings"):
            if phase3_gate.merge_gate(p):
                has_warnings = any((x or {}).get("status") == "auto_pass_with_warnings"
                    for x in (q.get("segments") or {}).values())
                q.update({"status": "pass_with_warnings" if has_warnings else "pass",
                          "finished_at": int(time.time()), "human_review_required": False,
                          "delivery_blocked": False})
                if p.get("manual_merge_required") is True:
                    p["merge_status"] = "ready"; p["merge_ready_at"] = int(time.time())
                    p.pop("merge_queued_at", None); p.pop("merge_error", None)
                else:
                    p["merge_status"] = "queued"; p["merge_queued_at"] = int(time.time())
                    p.pop("merge_error", None); actions["merge"] = True
            else:
                q.update({"status": "running", "human_review_required": False,
                          "delivery_blocked": False})
                p["merge_status"] = "quality_review"
                if controlled_resume:
                    p["status"] = "processing"
                    actions["create"] = _controlled_manual_queue_next(p, idx,
                        "前一分段单次 QA 明确 pass 后顺序放行")
                else: actions["create"] = True
        else:
            retry_ok = False if controlled_resume else _director_quality_retry_has_evidence(record)
            record["auto_retry_eligible"] = retry_ok
            if controlled_resume:
                record["auto_retry_block_reason"] = "controlled_manual_resume_requires_explicit_retry_approval"
            if retry_ok:
                if _director_quality_auto_repair_in_parent(p, idx, record):
                    actions["create"] = True
                else:
                    message = "第%d段有明确返修证据，但自动返修额度已达到上限；交付保持阻断" % (idx + 1)
                    q.update({"status":"failed", "error":message, "finished_at":int(time.time()),
                              "human_review_required":True, "delivery_blocked":True,
                              "auto_repair_limit_reached":True})
                    p["status"]="failed"; p["merge_status"]="failed"; p["merge_error"]=message
            else:
                record["auto_retry_block_reason"] = (
                    "primary_review_execution_error" if (record.get("execution_error") or record.get("error"))
                    else "no_timestamped_retry_required_evidence")
                message = "第%d段质检结论不确定或缺少可核验返修证据；已阻止交付，未消耗视频返修额度" % (idx + 1)
                q.update({"status":"uncertain", "error":message, "finished_at":int(time.time()),
                          "human_review_required":True, "delivery_blocked":True})
                p["status"]="failed"; p["merge_status"]="failed"; p["merge_error"]=message
    _director_quality_save(parent_id, save_result)
    if actions["merge"]:
        _auto_merge_worker_wake.set()
    elif actions["create"]:
        _video_scheduler_wake.set()

def _director_quality_process_parent(parent_id):
    """Automatically deliver only when every director QA segment explicitly passes."""
    parent = jobs_load().get(parent_id)
    if not _director_quality_job_in_autonomous_scope(parent):
        return
    if not isinstance(parent, dict) or not parent.get("director_quality_enabled"):
        return
    plan = parent.get("storyboard") or {}
    shots = plan.get("shots") or []
    segments = [x for x in parent.get("segments", []) if x.get("status") == "succeeded"]

    def stop_delivery(status, message):
        def finish(p):
            q = p.get("director_quality") or {}
            q.update({
                "status": status,
                "error": message,
                "finished_at": int(time.time()),
                "human_review_required": True,
                "delivery_blocked": True,
            })
            p["director_quality"] = q
            p["merge_status"] = "failed"
            p["merge_error"] = message
        _director_quality_save(parent_id, finish)

    if not shots or len(segments) != len(shots) or any(not (x.get("url") or x.get("video_url")) for x in segments):
        stop_delivery("error", "分段未全部成功或缺少有效导演分镜/视频地址；已停止交付")
        return
    token = cfg().get("token", "")
    if not token:
        stop_delivery("error", "缺少上游视觉审核凭据；已停止交付")
        return

    created_at = int((parent.get("director_quality") or {}).get("created_at") or time.time())
    _director_quality_save(parent_id, lambda p: p.update({
        "director_quality": {
            "status": "running", "created_at": created_at,
            "started_at": int(time.time()), "segments": {},
            "model": director_quality_review.VISION_MODEL,
            "human_review_required": False,
        }
    }))

    for seg in sorted(segments, key=lambda x: int(x.get("index", 0))):
        try:
            idx = int(seg.get("index", -1))
        except (TypeError, ValueError):
            idx = -1
        shot = shots[idx] if 0 <= idx < len(shots) else None
        if not shot:
            record = {
                "status": "error", "error": "找不到对应导演分镜",
                "human_review_required": True, "checked_at": int(time.time()),
            }
        else:
            try:
                cache_dir = OUT / "segments" / parent_id
                cache_dir.mkdir(parents=True, exist_ok=True)
                cache = cache_dir / ("seg_%02d.mp4" % idx)
                if cache.is_symlink() or not cache.resolve().is_relative_to((OUT / "segments").resolve()):
                    raise ValueError("非法片段缓存路径")
                if not cache.is_file() or cache.stat().st_size <= 0:
                    dl = download_segment_limited(seg.get("url") or seg.get("video_url"), cache)
                    if not dl.get("ok"):
                        raise ValueError("视频片段下载失败或超过缓存上限")
                result = director_quality_review.run_check(cache, shot, token, call)
                if not isinstance(result, dict) or result.get("status") not in ("pass", "review", "fail"):
                    raise director_quality_review.DirectorQualityError("视觉审核返回了无法识别的结果")
                record = {**result, "human_review_required": result.get("status") != "pass",
                          "checked_at": int(time.time())}
            except Exception as exc:
                safe_error = str(exc)[:280] if isinstance(exc, director_quality_review.DirectorQualityError) else "视觉审核执行失败或视频证据不可用"
                record = {
                    "status": "error", "error": safe_error,
                    "human_review_required": True, "checked_at": int(time.time()),
                }

        def save_one(p):
            q = p.setdefault("director_quality", {"status": "running", "segments": {}})
            q.setdefault("segments", {})[str(idx)] = record
            q["updated_at"] = int(time.time())
        _director_quality_save(parent_id, save_one)

    current = jobs_load().get(parent_id) or {}
    q_segments = (current.get("director_quality") or {}).get("segments") or {}
    expected_keys = {str(i) for i in range(len(shots))}
    actual_keys = set(q_segments) if isinstance(q_segments, dict) else set()
    records = [q_segments.get(str(i)) for i in range(len(shots))]
    statuses = [x.get("status") if isinstance(x, dict) else None for x in records]
    has_error = (actual_keys != expected_keys or len(statuses) != len(shots)
                 or any(x not in ("pass", "review", "fail") for x in statuses))
    has_fail = any(x == "fail" for x in statuses)
    has_review = any(x == "review" for x in statuses)

    # Strict delivery gate: ALL segments must have an explicit pass result.
    # Partial/uncertain checks normalize to review and therefore block auto-merge.
    if has_error or has_fail:
        if has_error:
            final_status = "error"
            reason = "自动视觉审核未能对全部分段给出有效结论；已安全停止交付"
        else:
            final_status = "fail"
            reason = "自动视觉审核发现明确失败项；已安全停止交付"
        stop_delivery(final_status, reason)
        # An automated terminal result must not wait for a person to clear it.
        _director_quality_save(parent_id, lambda p: (
            p["director_quality"].update({"human_review_required": False})
            if isinstance(p.get("director_quality"), dict) else None))
        return

    warning_count = sum(1 for status in statuses if status == "review")
    final_status = "pass_with_warnings" if warning_count else "pass"
    def finish(p):
        q = p.get("director_quality") or {}
        q.update({
            "status": final_status,
            "finished_at": int(time.time()),
            "human_review_required": False,
            "delivery_blocked": False,
            "warning_count": warning_count,
            "warning_summary": ("有 %d 个分段存在轻微/不确定项，自动保留警告后继续交付" % warning_count)
                if warning_count else None,
        })
        p["director_quality"] = q
        p["merge_status"] = "queued"
        p["merge_queued_at"] = int(time.time())
        p.pop("merge_error", None)
        if warning_count:
            p["merge_warning"] = "自动质检发现 %d 项非致命警告" % warning_count
        else:
            p.pop("merge_warning", None)
    _director_quality_save(parent_id, finish)
    _auto_merge_worker_wake.set()


def _director_quality_worker_loop():
    while not _director_quality_stop.is_set():
        work = _director_quality_next_work()
        if work:
            kind, jid, idx = work
            try:
                if kind == "segment":
                    _director_quality_process_segment(jid, idx)
                else:
                    _director_quality_process_parent(jid)
            except Exception:
                if kind == "segment" and _director_quality_review_only_enabled():
                    def mark_review_only_uncertain(p):
                        q = p.get("director_quality") or {}
                        rec = (q.get("segments") or {}).get(str(idx)) or {}
                        rec.update({"status": "uncertain", "review_only": True,
                                    "error": "review-only 视觉审核异常；未执行自动返修或交付",
                                    "human_review_required": True, "delivery_blocked": True,
                                    "checked_at": int(time.time())})
                        q.setdefault("segments", {})[str(idx)] = rec
                        q["updated_at"] = int(time.time())
                        p["director_quality"] = q
                    _director_quality_save(jid, mark_review_only_uncertain)
                elif kind == "segment":
                    def mark_uncertain(p):
                        q = p.get("director_quality") or {}
                        rec = (q.get("segments") or {}).get(str(idx)) or {}
                        rec.update({"status":"uncertain",
                                    "error":"后台自动质检执行异常；未触发视频返修或自动交付",
                                    "human_review_required":True, "delivery_blocked":True,
                                    "auto_retry_eligible":False,
                                    "auto_retry_block_reason":"qa_worker_execution_error",
                                    "checked_at":int(time.time())})
                        message = "第%d段视觉质检执行异常；已阻止交付，未消耗视频返修额度" % (idx + 1)
                        q.update({"status":"uncertain", "delivery_blocked":True,
                                  "human_review_required":True, "error":message,
                                  "finished_at":int(time.time())})
                        q.setdefault("segments", {})[str(idx)] = rec
                        p["director_quality"] = q
                        p["status"]="failed"; p["merge_status"]="failed"; p["merge_error"]=message
                    _director_quality_save(jid, mark_uncertain)
                else:
                    def mark_error(p):
                        q = p.get("director_quality") or {}
                        q.update({"status": "error", "error": "后台自动审核异常；已安全停止交付",
                                  "finished_at": int(time.time()), "human_review_required": False,
                                  "delivery_blocked": True})
                        p["director_quality"] = q
                        p["merge_status"] = "failed"
                        p["merge_error"] = q["error"]
                    _director_quality_save(jid, mark_error)
            continue
        _director_quality_wake.wait(2.0)
        _director_quality_wake.clear()


def _director_quality_worker_startup_enabled():
    """Permit a maintenance restart to load code without resuming billed visual QA."""
    return str(os.environ.get("AGNES_PAUSE_DIRECTOR_QUALITY_WORKER", "")).strip().lower() not in ("1", "true", "yes")


def start_director_quality_worker():
    global _director_quality_thread
    if _director_quality_thread and _director_quality_thread.is_alive(): return
    # Interrupted vision calls may have been billed; never blindly repeat them.
    review_only = _director_quality_review_only_enabled()
    with _jobs_lock:
        jobs=jobs_load(); changed=False
        for parent in jobs.values():
            if not isinstance(parent, dict):
                continue
            if not _director_quality_job_in_autonomous_scope(parent):
                continue
            if (parent.get("execution_v2") or {}).get("engine") == "p4":
                continue
            q=parent.get("director_quality") if isinstance(parent.get("director_quality"), dict) else {}
            if int(parent.get("director_quality_mode") or 0) >= 2:
                records=q.setdefault("segments", {})
                for seg in parent.get("segments", []):
                    if seg.get("status") != "succeeded":
                        continue
                    key=str(int(seg.get("index", -1)))
                    rec=records.get(key)
                    if isinstance(rec, dict) and rec.get("status") == "running":
                        rec.update({"status":"uncertain",
                                    "error":("review-only 中断；审核可能已计费，未自动重试" if review_only
                                             else "服务重启时视觉审核状态不确定；已转入自动复核/返修"),
                                    "human_review_required":True if review_only else False,
                                    "delivery_blocked":True, "checked_at":int(time.time())})
                        recovered_frames = _director_quality_recover_evidence_frames(parent.get("id") or "", int(seg.get("index", -1)))
                        if recovered_frames:
                            rec["evidence_frames"] = recovered_frames
                        if not review_only:
                            q.update({"status":"uncertain", "error":rec["error"],
                                      "human_review_required":False, "delivery_blocked":True})
                            parent["merge_status"]="quality_review"
                        changed=True
                    if not rec and not review_only:
                        records[key]={"status":"queued", "queued_at":int(time.time()),
                                      "human_review_required":False}
                        q.update({"status":"queued", "human_review_required":False,
                                  "delivery_blocked":True})
                        parent["merge_status"]="quality_review"
                        changed=True
                    elif (not review_only and isinstance(rec, dict)
                          and rec.get("status") in ("review", "uncertain", "fail")
                          and seg.get("status") == "succeeded"):
                        seg_index = int(seg.get("index", -1))
                        if _controlled_manual_resume_enabled(parent):
                            rec["auto_retry_eligible"] = False
                            rec["auto_retry_block_reason"] = "controlled_manual_resume_requires_explicit_retry_approval"
                            q.update({"status": "uncertain", "error": "受控续作分段等待人工裁定；启动恢复不自动返修",
                                      "human_review_required": True, "delivery_blocked": True})
                            parent["status"] = "failed"; parent["merge_status"] = "failed"
                            parent["merge_error"] = q["error"]; changed = True
                        elif _director_quality_retry_has_evidence(rec):
                            if _director_quality_auto_repair_in_parent(parent, seg_index, rec):
                                changed = True
                            else:
                                message = "第%d段返修额度已达到上限；交付保持阻断" % (seg_index + 1)
                                q.update({"status":"failed", "error":message,
                                          "finished_at":int(time.time()), "human_review_required":True,
                                          "delivery_blocked":True, "auto_repair_limit_reached":True})
                                parent["status"]="failed"; parent["merge_status"]="failed"; parent["merge_error"]=message
                                changed = True
                        else:
                            message = "第%d段历史质检状态缺少明确、带时间戳的返修证据；未自动重生成" % (seg_index + 1)
                            rec["auto_retry_eligible"] = False
                            rec["auto_retry_block_reason"] = "startup_recovery_without_timestamped_retry_evidence"
                            rec["delivery_blocked"] = True; rec["human_review_required"] = True
                            q.update({"status":"uncertain", "error":message, "finished_at":int(time.time()),
                                      "human_review_required":True, "delivery_blocked":True})
                            parent["status"]="failed"; parent["merge_status"]="failed"; parent["merge_error"]=message
                            changed = True
                q["schema_version"]=2
                parent["director_quality"]=q
            elif q.get("status")=="running":
                q["status"]="queued"; q["error"]="服务重启后自动恢复审核队列"; q["human_review_required"]=False; changed=True
        if changed: jobs_save(jobs)
    _director_quality_stop.clear()
    _director_quality_thread=threading.Thread(target=_director_quality_worker_loop,name="agnes-director-quality",daemon=True)
    _director_quality_thread.start(); _director_quality_wake.set()
    if not _director_quality_review_only_enabled():
        _video_scheduler_wake.set()


def _auto_merge_next_queued_job():
    """Return the oldest long-video job explicitly queued for automatic merge."""
    with _jobs_lock:
        jobs = jobs_load()
        rows = [
            (int(job.get("merge_queued_at") or job.get("created_at") or 0), jid)
            for jid, job in jobs.items()
            if isinstance(job, dict) and job.get("long")
            and (job.get("execution_v2") or {}).get("engine") != "p4"
            and job.get("merge_status") == "queued"
            and job.get("manual_merge_required") is not True
        ]
    return min(rows)[1] if rows else None


def _auto_merge_recover_interrupted():
    """Resume local FFmpeg jobs interrupted by a process restart."""
    changed = 0
    with _jobs_lock:
        jobs = jobs_load()
        for job in jobs.values():
            if not isinstance(job, dict) or not job.get("long"):
                continue
            if (job.get("execution_v2") or {}).get("engine") == "p4":
                continue
            if job.get("merge_status") == "merging":
                if job.get("manual_merge_required") is True:
                    job["merge_status"] = "ready"
                    job["merge_ready_at"] = int(time.time())
                    job["merge_error"] = "此受控续作任务要求人工明确启动合并；未自动恢复"
                else:
                    job["merge_status"] = "queued"
                    job["merge_queued_at"] = int(time.time())
                    job["merge_error"] = "服务重启中断了本地合成，已安全放回队列"
                changed += 1
        if changed:
            jobs_save(jobs)
    return changed


def _auto_merge_worker_loop():
    while not _auto_merge_worker_stop.is_set():
        parent_id = _auto_merge_next_queued_job()
        if parent_id:
            try:
                _merge_long_video_job(parent_id, auto=True)
            except Exception as exc:
                _merge_set_status(parent_id, "failed", "后台自动合成异常：" + str(exc)[:400])
            continue
        _auto_merge_worker_wake.wait(2.0)
        _auto_merge_worker_wake.clear()


def start_auto_merge_worker():
    """Recover interrupted local merges and start the persistent queue worker."""
    global _auto_merge_worker_thread
    if _auto_merge_worker_thread and _auto_merge_worker_thread.is_alive():
        return
    _auto_merge_recover_interrupted()
    _auto_merge_worker_stop.clear()
    _auto_merge_worker_thread = threading.Thread(
        target=_auto_merge_worker_loop, name="agnes-video-auto-merge", daemon=True)
    _auto_merge_worker_thread.start()
    _auto_merge_worker_wake.set()


def _sanitize_progress_int(value, default=0):
    """Return a safe progress value for persistence and frontend display.

    - ``None`` (progress key absent) -> ``default`` (0).
    - ``bool`` -> 0 or 100.
    - finite numeric (int/float) -> clamped to 0..100.
    - ``float('nan')`` / string ``"NaN"`` -> 0; ``float('inf')`` / ``"inf"``
      -> 100; ``-inf`` -> 0.
    - numeric strings (e.g. ``"50"``) -> 50 (clamped).
    - any other value that cannot be interpreted as a number (e.g. the
      literal string ``"unknown"``) -> returned unchanged, preserving the
      existing ``test_progress_non_numeric_ignored`` contract.  The frontend
      display separately guards against non-numeric progress so it never
      renders as ``NaN``.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return 100 if value else 0
    if isinstance(value, int):
        # Arbitrary-precision int: clamp directly without float conversion.
        return max(0, min(100, value))
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if number != number:  # NaN
        number = 0.0
    elif number == float("inf"):
        number = 100.0
    elif number == float("-inf"):
        number = 0.0
    return max(0, min(100, int(number)))


def _proxy_cache_path(jid: str) -> Path:
    """Return a stable per-job proxy cache path under OUT/proxy."""
    safe_jid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(jid))
    return OUT / "proxy" / ("%s.mp4" % safe_jid)


def normalize(j, live):
    merged = {**j, **live}
    s = str(merged.get("status", "unknown")).lower()
    mapping = {
        "queued": "queued",
        "pending": "queued",
        "starting": "queued",
        "in_progress": "processing",
        "processing": "processing",
        "running": "processing",
        "completed": "succeeded",
        "succeeded": "succeeded",
        "success": "succeeded",
        "failed": "failed",
        "error": "failed",
        "cancelled": "canceled",
        "canceled": "canceled",
    }
    merged["status"] = mapping.get(s, s)
    merged["progress"] = _sanitize_progress_int(merged.get("progress"), 0)
    return merged


def _job_record(jid, model, prompt, image, video_id, upstream_resp, model_params=None):
    """Build a minimal job record to persist. Do NOT store the full upstream response."""
    rec = {
        "id": jid,
        "video_id": video_id,
        "model": model,
        "prompt": prompt,
        "status": "queued",
        "progress": 0,
        "input_type": "image+text" if image else "text",
        "created_at": int(time.time()),
    }
    if model_params:
        for k, v in model_params.items():
            if v is not None:
                rec[k] = v
    return rec


def _persist_long_video_poll_updates(parent_id, fallback_parent, local_segments, polled_indices):
    """Merge only poll attempts made by this request into the latest parent."""
    enqueue_merge = False
    enqueue_quality = False
    enqueue_create = False
    cleanup_assets = []
    with _jobs_lock:
        jobs = jobs_load()
        latest = jobs.get(parent_id)
        if not isinstance(latest, dict):
            latest = fallback_parent
        local_by_index = {int(x.get("index", -1)): x for x in local_segments}
        latest_segs = latest.get("segments", [])
        for latest_seg in latest_segs:
            idx = int(latest_seg.get("index", -1))
            if idx not in polled_indices:
                continue
            local_seg = local_by_index.get(idx)
            if not local_seg:
                continue
            local_vid = local_seg.get("video_id")
            if not local_vid or latest_seg.get("video_id") != local_vid:
                # Never overwrite queue metadata with a stale segment snapshot.
                continue
            for key in ("status", "progress", "url", "video_url", "message",
                        "error_code", "poll_attempts", "next_poll_at", "last_poll_error"):
                if key in local_seg:
                    latest_seg[key] = local_seg[key]
                else:
                    latest_seg.pop(key, None)
            if local_seg.get("url"):
                latest_seg["video_url"] = local_seg["url"]
            child = jobs.get(local_vid)
            if isinstance(child, dict):
                for key in ("status", "progress", "url", "video_url", "message", "error_code"):
                    if key in latest_seg:
                        child[key] = latest_seg[key]
                    else:
                        child.pop(key, None)
                jobs[local_vid] = child

        latest_segs = latest.get("segments", [])
        num = len(latest_segs)
        newly_succeeded = [idx for idx in polled_indices
                           if local_by_index.get(idx, {}).get("status") == "succeeded"]
        phase3_mode = (latest.get("director_quality_enabled")
                       and int(latest.get("director_quality_mode") or 0) >= 2)
        terminal_qa_blocked = False
        if phase3_mode:
            enqueue_create = False
            qa = latest.setdefault("director_quality", {"schema_version": 2, "status": "queued", "segments": {}})
            qa["schema_version"] = 2
            records = qa.setdefault("segments", {})
            terminal_qa_blocked = (
                qa.get("status") in ("uncertain", "failed", "error")
                and (qa.get("delivery_blocked") is True or qa.get("human_review_required") is True)
            )
            if terminal_qa_blocked:
                # A late provider poll must not reopen a terminal QA rejection
                # or queue downstream work from stale pending segment metadata.
                qa["delivery_blocked"] = True
                qa["human_review_required"] = True
                latest["merge_status"] = "failed"
                enqueue_quality = False
                enqueue_create = False
                enqueue_merge = False
            else:
                for idx in newly_succeeded:
                    key = str(int(idx))
                    record = records.get(key)
                    if not isinstance(record, dict):
                        records[key] = {"status": "queued", "queued_at": int(time.time()),
                                        "human_review_required": True}
                        enqueue_quality = True
                    elif record.get("status") == "queued":
                        enqueue_quality = True
                qa.setdefault("created_at", int(time.time()))
                if any((records.get(str(int(idx))) or {}).get("status") in ("review", "uncertain", "fail", "error")
                       for idx in records):
                    qa["delivery_blocked"] = True
                    qa["human_review_required"] = True
                else:
                    qa["delivery_blocked"] = True  # until all segment gates pass
                    qa["human_review_required"] = True
                latest["merge_status"] = "quality_review"
        else:
            enqueue_create = bool(newly_succeeded)
        total_progress = sum(
            int(value) if isinstance(value := _sanitize_progress_int(x.get("progress"), 0), (int, float)) else 0
            for x in latest_segs)
        has_pending_create = any(
            not x.get("video_id") and x.get("status") in
            ("pending_creation", "creating", "retry_wait") for x in latest_segs)
        has_active_generation = any(
            bool(x.get("video_id")) and x.get("status") in ("queued", "processing")
            for x in latest_segs)
        has_failed = any(x.get("status") in ("failed", "needs_review") for x in latest_segs)
        all_done = bool(num) and all(x.get("status") == "succeeded" for x in latest_segs)
        if terminal_qa_blocked:
            # Terminal QA rejection outranks leftover pending segments; those
            # segments intentionally remain unsubmitted and must not revive the job.
            latest["status"] = "failed"
            latest["merge_status"] = "failed"
            if not latest.get("merge_error"):
                latest["merge_error"] = qa.get("error") or "导演质检未通过；交付保持阻断"
        elif has_failed and (latest.get("continuity") or {}).get("enabled"):
            # Downstream director shots stay unsubmitted after a failed predecessor.
            latest["status"] = "failed"
        elif has_pending_create or has_active_generation:
            latest["status"] = "processing"
        elif has_failed:
            latest["status"] = "failed"
        elif all_done:
            latest["status"] = "succeeded"
            latest["progress"] = 100
            if latest.get("director_quality_enabled") and int(latest.get("director_quality_mode") or 0) >= 2:
                latest["merge_status"] = "quality_review"
                qa = latest.setdefault("director_quality", {"schema_version": 2, "status": "queued", "segments": {}})
                qa["schema_version"] = 2
                qa.setdefault("created_at", int(time.time()))
                qa.setdefault("segments", {})
            elif latest.get("director_quality_enabled"):
                qa=latest.get("director_quality") or {}
                if qa.get("status") in (None, "pending"):
                    latest["director_quality"]={"status":"queued","created_at":int(time.time()),"segments":{},"human_review_required":True}
                    latest["merge_status"]="quality_review"
                    enqueue_quality=True
            elif latest.get("merge_status") not in ("merged", "merging", "queued", "failed"):
                latest["merge_status"] = "queued"
                latest["merge_queued_at"] = int(time.time())
                enqueue_merge = True
        else:
            latest["status"] = "processing"
        if num and not all_done:
            latest["progress"] = int(total_progress / num)
        # Revoke temporary, publicly accessible keyframes after the video API
        # has finished consuming them. This is shared by browser and background polls.
        for terminal_seg in latest_segs:
            if int(terminal_seg.get("index", -1)) not in polled_indices:
                continue
            if terminal_seg.get("status") in ("succeeded", "failed", "canceled"):
                asset = terminal_seg.get("continuity_public_asset")
                if isinstance(asset, dict):
                    cleanup_assets.append((int(terminal_seg.get("index", -1)),
                                           terminal_seg.get("video_id"), copy.deepcopy(asset)))
        jobs[parent_id] = latest
        jobs_save(jobs)
        result = copy.deepcopy(latest)
    for cleanup_index, cleanup_video_id, cleanup_asset in cleanup_assets:
        try:
            revoked = video_continuity.revoke_public_end_frame(cleanup_asset)
        except Exception:
            revoked = False
        if revoked:
            def clear_public_asset(_p, seg):
                if seg.get("video_id") == cleanup_video_id:
                    seg.pop("continuity_public_asset", None)
                    seg["continuity_public_asset_revoked_at"] = int(time.time())
            _video_parent_update(parent_id, cleanup_index, clear_public_asset)
    if enqueue_merge:
        _auto_merge_worker_wake.set()
    if enqueue_quality:
        _director_quality_wake.set()
    if enqueue_create:
        _video_scheduler_wake.set()
    return result


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def sendj(self, o, status=200):
        b = json.dumps(o, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        # HEAD responses must not carry a body (RFC 7231): keep the status
        # and headers identical to GET, but suppress the JSON payload.
        if self.command != "HEAD":
            self.wfile.write(b)

    def _auth_ok(self) -> bool:
        """Check the web access token. Return True if valid."""
        provided = get_bearer_token(self.headers)
        return verify_web_token(provided)

    def _require_auth(self) -> bool:
        """Reject with 401 if the web token is missing or invalid. Return True to proceed."""
        if not self._auth_ok():
            self.sendj({"error": "未授权或令牌无效。请重新输入网站访问令牌。"}, 401)
            return False
        return True

    def _mcp_video_submit_ok(self) -> bool:
        """Authorize only the fixed local MCP video-submit capability."""
        if self.client_address[0] != "127.0.0.1":
            return False
        provided = self.headers.get("X-Video-Studio-MCP-Capability", "")
        if not provided:
            return False
        cap_path = DATA / ".mcp-video-submit-capability"
        try:
            if DATA.is_symlink() or not DATA.is_dir():
                return False
            st = cap_path.lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or stat.S_IMODE(st.st_mode) != 0o600 or not 48 <= st.st_size <= 256):
                return False
            expected = cap_path.read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{48,128}", expected):
                return False
            return hmac.compare_digest(provided, expected)
        except Exception:
            return False

    def _require_proxy_auth(self, jid: str) -> bool:
        """Allow Bearer auth or a short-lived job-bound signature for proxy playback."""
        if self._auth_ok():
            return True
        q = parse_qs(urlparse(self.path).query)
        purpose = (q.get("purpose") or [""])[0]
        method = (q.get("method") or [""])[0]
        exp_str = (q.get("exp") or [""])[0]
        sig = (q.get("sig") or [""])[0]
        disposition = (q.get("disposition") or [""])[0]
        if not any((purpose, method, exp_str, sig, disposition)):
            return self._require_auth()
        if purpose != "proxy" or method != "GET" or disposition != "inline":
            self.sendj({"error": "播放签名无效"}, 403)
            return False
        resource = "short-proxy:" + str(jid)
        ok, reason, _ = _verify_play_signature(resource, purpose, method, exp_str, sig, disposition)
        if ok:
            return True
        status_map = {"secret_unset": 403, "missing": 403, "malformed": 403, "expired": 410, "invalid": 403}
        self.sendj({"error": "播放签名无效（%s）" % reason}, status_map.get(reason, 403))
        return False

    def _require_download_auth(self) -> bool:
        """Allow Bearer OR short-lived signed URL for /api/download only.

        Preferred path: the existing Bearer token (unchanged behavior,
        always served inline).  Fallback: a short-lived signed playback
        URL, whose disposition (inline/attachment) is bound into the
        signature and cannot be overridden by the client.  Fails closed
        (403) when AGNES_PLAY_SECRET is not configured and no valid
        Bearer is present, so an unconfigured environment never opens
        signed downloads.  All other /api/* routes remain Bearer-only.
        """
        self._verified_disposition = "inline"
        if self._auth_ok():
            return True

        q = parse_qs(urlparse(self.path).query)
        purpose = (q.get("purpose") or [""])[0]
        method = (q.get("method") or [""])[0]
        exp_str = (q.get("exp") or [""])[0]
        sig = (q.get("sig") or [""])[0]
        disposition = (q.get("disposition") or [""])[0]
        basename = self.path[len("/api/download/"):].split("?", 1)[0]

        # Method binding (production contract): the issuer
        # (_handle_playlink) only signs method="GET".  The verifier must
        # enforce that the signed `method` param is exactly "GET":
        #   - a GET request consumes the GET-signed URL;
        #   - a HEAD request may reuse the GET-signed URL for metadata
        #     probing (headers only, no body);
        #   - no other method value is accepted, so a hypothetical
        #     HEAD-only signature can never authorize a GET download.
        if method != "GET":
            self.sendj({"error": "播放签名无效（method）"}, 403)
            return False

        ok, reason, disp_used = _verify_play_signature(
            basename, purpose, method, exp_str, sig, disposition)
        if ok:
            self._verified_disposition = disp_used
            return True

        status_map = {
            "secret_unset": 403,  # fail closed when secret not configured
            "missing": 403,
            "malformed": 403,
            "expired": 410,
            "invalid": 403,
        }
        code = status_map.get(reason, 403)
        self.sendj({"error": "播放签名无效（%s）" % reason}, code)
        return False

    def _handle_playlink(self, jid: str, disposition: str = "inline") -> None:
        """GET /api/jobs/<jid>/playlink[?disposition=attachment] — Bearer only.

        Issues a short-lived signed URL for the merged long-video MP4 so a
        native <video> element can play without carrying the Authorization
        header, and so the download anchor can fetch a reliable attachment
        download.  The disposition is bound into the signature (whitelist:
        inline/attachment); the client cannot override response headers.
        Only available when AGNES_PLAY_SECRET is configured (fail closed
        -> 503 otherwise).
        """
        if disposition not in PLAY_DISPOSITIONS:
            return self.sendj({"error": "非法 disposition 值"}, 400)
        if not _play_secret():
            return self.sendj({"error": "播放签名未配置，无法签发"}, 503)

        jobs = jobs_load()
        j = jobs.get(jid)
        if not j:
            return self.sendj({"error": "找不到任务"}, 404)
        if not j.get("long"):
            if str(j.get("status", "")).lower() not in ("succeeded", "completed", "success"):
                return self.sendj({"error": "短视频尚未生成完成"}, 409)
            src_url = j.get("video_url") or j.get("url") or j.get("output_url")
            if not src_url:
                return self.sendj({"error": "任务尚无可播放视频 URL"}, 404)
            if not _is_allowed_video_source(src_url, job=j):
                return self.sendj({"error": "视频源不在白名单内"}, 400)
            exp = int(time.time()) + 600
            resource = "short-proxy:" + str(jid)
            sig = _issue_play_sig(resource, exp, purpose="proxy", method="GET", disposition="inline")
            url = ("/api/jobs/%s/proxy?purpose=proxy&method=GET&exp=%d&disposition=inline&sig=%s"
                   % (quote(str(jid), safe=""), exp, sig))
            return self.sendj({"url": url, "exp": exp, "expires_in": 600, "disposition": "inline"})
        # Playback is gated by the merged artifact, not the aggregate source-job
        # status. A parent can remain failed/processing when a disabled timeline
        # segment failed or is still pending, while the enabled clips have been
        # validated and successfully merged. The merge route owns that validation.
        if j.get("merge_status") != "merged":
            return self.sendj({"error": "长视频尚未合并完成"}, 403)

        merged_file = j.get("merged_file")
        if not merged_file:
            return self.sendj({"error": "缺少合并文件"}, 403)

        basename = str(merged_file).split("/")[-1]
        if not basename or not basename.endswith(".mp4") or "/" in basename or ".." in basename:
            return self.sendj({"error": "非法文件名"}, 400)

        # Re-run the same path safety checks as /api/download.
        safe_path = OUT / basename
        try:
            resolved = safe_path.resolve()
            out_resolved = OUT.resolve()
            if hasattr(resolved, "is_relative_to"):
                inside = resolved.is_relative_to(out_resolved)
            else:
                inside = str(resolved).startswith(str(out_resolved))
            if not inside or not resolved.is_file():
                return self.sendj({"error": "文件不存在"}, 404)
        except Exception:
            return self.sendj({"error": "文件不存在"}, 404)

        exp = int(time.time()) + 600  # 600s TTL
        sig = _issue_play_sig(basename, exp, purpose="play", method="GET",
                              disposition=disposition)
        url = ("/api/download/%s?purpose=play&method=GET&exp=%d&disposition=%s&sig=%s"
               % (quote(basename), exp, disposition, sig))
        return self.sendj({"url": url, "exp": exp, "expires_in": 600,
                           "disposition": disposition})

    def body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n > 7 * 1024 * 1024:
            raise ValueError("请求过大")
        return json.loads(self.rfile.read(n) or b"{}")

    def _get_timeline_edit(self, jid: str) -> None:
        """GET /api/jobs/<jid>/edit — read-only timeline editor payload.

        Long-video tasks only.  A legacy long task without a persisted
        edit gets a default timeline model generated and validated,
        but the persisted job is never modified.  No upstream Agnes
        calls are made.
        """
        jobs = jobs_load()
        j = jobs.get(jid)
        if not j:
            return self.sendj({"error": "找不到任务"}, 404)
        if not j.get("long"):
            return self.sendj({"error": "仅长视频任务支持时间线编辑"}, 400)
        edit_input = j.get("edit")
        if edit_input is not None and not isinstance(edit_input, dict):
            return self.sendj({"error": "edit 字段无效"}, 400)
        try:
            validated = timeline_model.validate_timeline(
                j, None if edit_input is None else copy.deepcopy(edit_input))
        except ValueError as e:
            return self.sendj({"error": str(e)}, 400)
        return self.sendj({
            "edit": {"clips": validated["clips"]},
            "total_duration": validated["total_duration"],
        })

    def _post_timeline_edit(self, jid: str, d) -> None:
        """POST /api/jobs/<jid>/edit — persist a validated timeline edit.

        Long-video tasks only.  The input edit is deep-copied before
        validation so caller structures are never mutated in place.
        Persistence re-loads the latest jobs under _jobs_lock, re-validates
        against the current parent record, updates ONLY this job's edit
        field, then saves — never based on a stale snapshot.  No upstream
        Agnes calls are made.
        """
        if not isinstance(d, dict):
            return self.sendj({"error": "请求体必须为 JSON 对象"}, 400)
        edit_input = d.get("edit")
        if not isinstance(edit_input, dict):
            return self.sendj({"error": "必须提供 edit 对象"}, 400)
        # Fast reject against the current parent (re-checked under the lock).
        jobs = jobs_load()
        j = jobs.get(jid)
        if not j:
            return self.sendj({"error": "找不到任务"}, 404)
        if not j.get("long"):
            return self.sendj({"error": "仅长视频任务支持时间线编辑"}, 400)
        if (j.get("execution_v2") or {}).get("engine") == "p4":
            return self.sendj({"error": "P4 canary 的 Stage D 编辑/合并许可尚未接入，暂不允许修改时间线"}, 409)
        try:
            pre = timeline_model.validate_timeline(j, copy.deepcopy(edit_input))
        except ValueError as e:
            return self.sendj({"error": str(e)}, 400)
        if not any(c.get("enabled") for c in pre["clips"]):
            return self.sendj({"error": "至少需要启用一个片段"}, 400)
        # Persist: reload latest state inside the lock so concurrent updates
        # to the job are never clobbered by a stale snapshot.
        enqueue_merge = False
        with _jobs_lock:
            fresh_jobs = jobs_load()
            j2 = fresh_jobs.get(jid)
            if not j2:
                return self.sendj({"error": "找不到任务"}, 404)
            if not j2.get("long"):
                return self.sendj({"error": "仅长视频任务支持时间线编辑"}, 400)
            if (j2.get("execution_v2") or {}).get("engine") == "p4":
                return self.sendj({"error": "P4 canary 的 Stage D 编辑/合并许可尚未接入，暂不允许修改时间线"}, 409)
            try:
                validated = timeline_model.validate_timeline(
                    j2, copy.deepcopy(edit_input))
            except ValueError as e:
                return self.sendj({"error": str(e)}, 400)
            if not any(c.get("enabled") for c in validated["clips"]):
                return self.sendj({"error": "至少需要启用一个片段"}, 400)
            normalized_edit = {"clips": validated["clips"]}
            if j2.get("edit") != normalized_edit:
                segment_by_index = {
                    seg.get("index"): seg for seg in j2.get("segments", [])
                    if isinstance(seg, dict) and isinstance(seg.get("index"), int)
                    and not isinstance(seg.get("index"), bool)
                }
                enabled_indexes = [
                    clip["seg_index"] for clip in normalized_edit["clips"]
                    if clip.get("enabled") is True
                ]
                enabled_succeeded = bool(enabled_indexes) and all(
                    isinstance(segment_by_index.get(idx), dict)
                    and segment_by_index[idx].get("status") == "succeeded"
                    for idx in enabled_indexes
                )
                # A changed timeline makes any previously merged output stale.
                # Keep the old file on disk, but remove its persisted pointer so
                # the merge route cannot incorrectly reuse it as the new edit.
                j2["merge_status"] = "queued" if enabled_succeeded else "pending"
                enqueue_merge = enabled_succeeded
                j2.pop("merge_error", None)
                j2.pop("merged_file", None)
                j2.pop("merged_size", None)
                j2.pop("merged_edit_sha256", None)
            j2["edit"] = normalized_edit
            jobs_save(fresh_jobs)
        if enqueue_merge:
            _auto_merge_worker_wake.set()
        return self.sendj({
            "edit": {"clips": validated["clips"]},
            "total_duration": validated["total_duration"],
        })

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            b = (ROOT / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if p in ("/tools/shot-roi-annotator", "/tools/shot-roi-annotator.js", "/tools/shot-roi-workbench.js"):
            # Static UI has no project data or secrets; all /api/* data calls remain authenticated.
            candidate = ROOT / "video_architecture/candidates/qa_motion_conflict_guard_20261120"
            if p.endswith("annotator"):
                filename = "shot_roi_annotator_workbench.html"
            elif p.endswith("annotator.js"):
                filename = "shot_roi_annotator_workbench.js"
            else:
                filename = "shot_roi_workbench.js"
            content_type = "text/html; charset=utf-8" if filename.endswith(".html") else "application/javascript; charset=utf-8"
            b = (candidate / filename).read_bytes()
            self.send_response(200); self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(b))); self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD": self.wfile.write(b)
            return
        # /api/download supports Bearer OR short-lived signed URL;
        # all other /api/* routes remain Bearer-only.
        proxy_auth_match = re.match(r"^/api/jobs/([^/]+)/proxy$", p)
        if p.startswith("/api/download/"):
            if not self._require_download_auth():
                return
        elif proxy_auth_match:
            if not self._require_proxy_auth(proxy_auth_match.group(1)):
                return
        elif p.startswith("/api/") and not self._require_auth():
            return
        evidence_match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_-]{1,80})/director-quality/evidence/(\d{1,2})/([A-Za-z0-9_.-]{1,100}\.jpg)", p)
        if evidence_match:
            jid, index_text, filename = evidence_match.groups()
            index = int(index_text)
            parent = jobs_load().get(jid)
            record = (((parent or {}).get("director_quality") or {}).get("segments") or {}).get(str(index)) or {}
            allowed = {str(x.get("file_name")) for x in record.get("evidence_frames") or [] if isinstance(x, dict)}
            if filename not in allowed:
                return self.sendj({"error": "找不到该质检证据帧"}, 404)
            base = DATA / "director_quality_evidence"
            root = base / jid / ("seg_%02d" % index)
            path = root / filename
            try:
                resolved_root = root.resolve()
                resolved = path.resolve()
                job_root = base / jid
                if (base.is_symlink() or job_root.is_symlink() or root.is_symlink() or path.is_symlink()
                        or not resolved.is_relative_to(resolved_root)
                        or not resolved_root.is_relative_to(base.resolve())
                        or not resolved.is_file()):
                    return self.sendj({"error": "质检证据路径无效"}, 404)
                raw = resolved.read_bytes()
                if not raw.startswith(b"\xff\xd8\xff") or not raw or len(raw) > 512 * 1024:
                    return self.sendj({"error": "质检证据文件无效"}, 404)
            except Exception:
                return self.sendj({"error": "质检证据文件不可用"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)
            return

        roi_context_match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_.-]{1,80})/director-quality/roi-context/(\d{1,2})", p)
        if roi_context_match:
            try:
                with _jobs_lock:
                    context = shot_roi_workbench_api.get_roi_context(
                        DATA, jobs_load(), roi_context_match.group(1), int(roi_context_match.group(2)))
                return self.sendj(context)
            except shot_roi_workbench_api.ROIWorkbenchError as exc:
                return self.sendj({"error": exc.code}, exc.status)

        ai2_request_match = re.fullmatch(r"/api/ai-director/tasks/by-request/([a-f0-9]{32})", p)
        if ai2_request_match:
            try:
                task = ai_director_task_store.get_task_by_request(
                    DATA, ai2_request_match.group(1), get_bearer_token(self.headers))
                return self.sendj(task)
            except ai_director_task_store.TaskStoreError:
                return self.sendj({"error": "策划任务不存在或无权访问"}, 404)

        if p == "/api/spatial-plans/wuyandushang_xilou_v1":
            try:
                preset_path = ROOT / "data" / "spatial_plans" / "wuyandushang_xilou_v1.json"
                if preset_path.is_symlink() or not preset_path.is_file():
                    return self.sendj({"error": "空间方案文件不可用"}, 404)
                preset = json.loads(preset_path.read_text(encoding="utf-8"))
                # Always validate the static preset before returning it to a client.
                checked = video_spatial_plan.validate_spatial_plan(preset, 6)
                return self.sendj(checked)
            except Exception:
                return self.sendj({"error": "空间方案读取或校验失败"}, 500)

        if p == "/api/video-presets/sunset_beach_v1":
            try:
                preset_path = DATA / "video_presets" / "sunset_beach_v1.json"
                if preset_path.is_symlink() or not preset_path.is_file():
                    return self.sendj({"error": "夕阳分镜方案文件不可用"}, 404)
                preset = json.loads(preset_path.read_text(encoding="utf-8"))
                raw_storyboard = preset.get("storyboard") if isinstance(preset, dict) else None
                raw_spatial = preset.get("spatial_plan") if isinstance(preset, dict) else None
                checked_storyboard = storyboard_director.validate_plan(
                    raw_storyboard, 30, [], "夕阳海滩：一个人沿海边走向落日，停下脚步静静看夕阳。")
                if (checked_storyboard.get("preflight") or {}).get("status") != "ready":
                    return self.sendj({"error": "夕阳分镜未通过本地动作与连续性预检"}, 422)
                prompts = storyboard_director.build_segment_prompts(checked_storyboard)
                checked_spatial = video_spatial_plan.validate_spatial_plan(raw_spatial, 3)
                prompts = [video_spatial_plan.append_segment_prompt(value, checked_spatial, i)
                           for i, value in enumerate(prompts)]
                if len(prompts) != 3:
                    return self.sendj({"error": "夕阳方案分段数量不匹配"}, 422)
                return self.sendj({"id": "sunset_beach_v1", "title": "落日余晖｜夕阳海滩",
                                   "target_seconds": 30, "preflight": checked_storyboard["preflight"],
                                   "storyboard": raw_storyboard, "spatial_plan": raw_spatial})
            except Exception:
                return self.sendj({"error": "夕阳分镜读取或本地校验失败"}, 500)

        ai2_task_match = re.fullmatch(r"/api/ai-director/tasks/([a-f0-9]{32})", p)
        if ai2_task_match:
            try:
                task = ai_director_task_store.get_task(
                    DATA, ai2_task_match.group(1), get_bearer_token(self.headers))
                return self.sendj(task)
            except ai_director_task_store.TaskStoreError:
                return self.sendj({"error": "策划任务不存在或无权访问"}, 404)

        if p == "/api/config":
            c = cfg()
            return self.sendj({"token_set": bool(c.get("token")),
                               "zhipu_key_set": bool(cogvideox_backend.get_zhipu_api_key(c)),
                               "video_spatial_plan_version": 1,
                               "ai_director_p5_shadow_enabled": c.get("ai_director_p5_shadow_enabled") is True,
                               "ai_director_p6_shadow_enabled": c.get("ai_director_p6_shadow_enabled") is True,
                               "ai_director_p6_1_shadow_enabled": c.get("ai_director_p6_1_shadow_enabled") is True,
                               "ai_director_p6_2_shadow_enabled": c.get("ai_director_p6_2_shadow_enabled") is True,
                               "ai_director_p7_v2_shadow_enabled": c.get("ai_director_p7_v2_shadow_enabled", True) is not False})
        if p == "/api/jobs/list":
            return self.sendj(list(jobs_load().values())[::-1])
        # ---- Segment cache: GET /api/jobs/<jid>/segments/<seg_index> ----
        seg_match = re.match(r"^/api/jobs/([^/]+)/segments/(\d{1,2})$", p)
        if seg_match:
            seg_jid = seg_match.group(1)
            seg_index = int(seg_match.group(2))

            jobs = jobs_load()
            j = jobs.get(seg_jid)
            if not j:
                return self.sendj({"error": "找不到任务"}, 404)
            if not j.get("long"):
                return self.sendj({"error": "仅长视频任务支持片段缓存"}, 400)

            segs = j.get("segments", [])
            if seg_index >= len(segs):
                return self.sendj({"error": "片段索引超出范围"}, 400)
            seg = segs[seg_index]
            if seg.get("status") != "succeeded":
                return self.sendj({"error": "片段尚未完成，无法缓存"}, 409)

            seg_url = seg.get("url") or seg.get("video_url")
            if not seg_url:
                return self.sendj({"error": "片段缺少下载 URL"}, 404)

            # Build safe cache path: OUT/segments/<jid>/seg_<idx:02d>.mp4
            cache_dir = OUT / "segments" / seg_jid
            cache_path = cache_dir / ("seg_%02d.mp4" % seg_index)
            # Security: resolve and verify inside OUT/segments/<jid>.
            try:
                resolved_cache = cache_path.resolve()
                out_resolved = OUT.resolve()
                cache_dir_resolved = (OUT / "segments").resolve()
                cache_ok = (
                    resolved_cache.is_relative_to(cache_dir_resolved)
                    and resolved_cache.name == cache_path.name
                    and not resolved_cache.is_symlink()
                )
                if not cache_ok:
                    return self.sendj({"error": "非法缓存路径"}, 400)
            except Exception:
                return self.sendj({"error": "非法缓存路径"}, 400)

            # Acquire per-(jid, seg_index) lock to prevent concurrent duplicate downloads
            lock = _seg_cache_lock(seg_jid, seg_index)
            with lock:
                # Double-check: cache may have been filled by a concurrent request
                cache_hit = (
                    cache_path.is_file()
                    and not cache_path.is_symlink()
                    and cache_path.stat().st_size > 0
                )
                if not cache_hit:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    dl_result = download_segment_limited(str(seg_url), cache_path)
                    if not dl_result["ok"]:
                        part = cache_path.with_suffix(".part")
                        if part.exists():
                            part.unlink(missing_ok=True)
                        if dl_result.get("error") == "download exceeds max size":
                            return self.sendj(
                                {"error": "片段文件超过缓存上限"},
                                400,
                            )
                        return self.sendj(
                            {"error": "片段下载失败"},
                            502,
                        )

            # Read file for streaming
            try:
                if not cache_path.is_file() or cache_path.is_symlink():
                    return self.sendj({"error": "非法缓存路径"}, 400)
                fsize = cache_path.stat().st_size
            except OSError:
                return self.sendj({"error": "缓存文件不可读"}, 500)
            if fsize == 0:
                return self.sendj({"error": "缓存文件为空"}, 500)

            # Probe actual video duration (local ffprobe only; no network)
            actual_duration = probe_video_duration(cache_path)

            # Parse Range header for partial content support
            range_header = self.headers.get("Range", "")
            range_kind, start, end = parse_range_header(range_header, fsize)

            if range_kind == "invalid":
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % fsize)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

            if range_kind == "valid":
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, fsize))
                self.send_header("Content-Length", str(end - start + 1))
                if actual_duration is not None:
                    self.send_header("X-Source-Duration", str(actual_duration))
                else:
                    self.send_header("X-Source-Duration-Available", "false")
                self.end_headers()
                try:
                    with open(cache_path, "rb") as f:
                        f.seek(start)
                        remaining = end - start + 1
                        while remaining > 0:
                            chunk = f.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                except OSError:
                    pass
            else:
                # Full file: 200
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(fsize))
                if actual_duration is not None:
                    self.send_header("X-Source-Duration", str(actual_duration))
                else:
                    self.send_header("X-Source-Duration-Available", "false")
                self.end_headers()
                try:
                    with open(cache_path, "rb") as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                except OSError:
                    pass
            return

        # ---- Short-video proxy: GET /api/jobs/<jid>/proxy ----
        # Must be matched BEFORE the generic /api/jobs/<jid> block below,
        # otherwise jid would be mis-parsed as the literal string "proxy".
        # Serves the short-video's upstream CDN file via a local, whitelisted,
        # byte-capped download cache (OUT/proxy/<jid>.mp4) so mobile browsers
        # can play/seek inline without reaching the external CDN directly.
        proxy_match = re.match(r"^/api/jobs/([^/]+)/proxy$", p)
        if proxy_match:
            proxy_jid = proxy_match.group(1)
            jobs = jobs_load()
            j = jobs.get(proxy_jid)
            if not j:
                return self.sendj({"error": "找不到任务"}, 404)
            src_url = j.get("video_url") or j.get("url") or j.get("output_url")
            if not src_url:
                return self.sendj({"error": "任务尚无可播放视频 URL"}, 404)
            if j.get("long"):
                return self.sendj({"error": "长视频请使用合并输出或片段缓存"}, 400)
            cog_provider = "cogvideox-flash" if _is_cogvideox_job(j) else None
            if not _is_allowed_video_source(src_url, job=j):
                return self.sendj({"error": "视频源不在白名单内"}, 400)
            proxy_cache = _proxy_cache_path(proxy_jid)
            lock = _seg_cache_lock(proxy_jid, -1)
            with lock:
                cache_hit = (
                    proxy_cache.is_file()
                    and not proxy_cache.is_symlink()
                    and proxy_cache.stat().st_size > 0
                )
                if not cache_hit:
                    proxy_cache.parent.mkdir(parents=True, exist_ok=True)
                    dl_kwargs = {"max_bytes": PROXY_CACHE_MAX_BYTES}
                    if cog_provider:
                        dl_kwargs["provider"] = cog_provider
                    dl = download_segment_limited(str(src_url), proxy_cache, **dl_kwargs)
                    if not dl["ok"]:
                        part = proxy_cache.with_suffix(".part")
                        if part.exists():
                            part.unlink(missing_ok=True)
                        if dl.get("error") == "download exceeds max size":
                            return self.sendj({"error": "视频文件超过缓存上限"}, 400)
                        return self.sendj({"error": "视频下载失败，请稍后重试"}, 502)
            try:
                resolved = proxy_cache.resolve()
                out_resolved = OUT.resolve()
                if not resolved.is_relative_to(out_resolved) or not resolved.is_file():
                    return self.sendj({"error": "缓存文件不存在"}, 404)
                fsize = resolved.stat().st_size
                action, start, end = _mp4_range_plan(self.headers.get("Range", ""), fsize)
                if action == "unsatisfiable":
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % fsize)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                disposition = 'inline; filename="%s.mp4"' % re.sub(r"[^A-Za-z0-9_.-]", "_", proxy_jid)
                if action == "partial":
                    length = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, fsize))
                    self.send_header("Content-Length", str(length))
                    self.send_header("Content-Disposition", disposition)
                    self.end_headers()
                    with open(resolved, "rb") as f:
                        f.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = f.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(fsize))
                    self.send_header("Content-Disposition", disposition)
                    self.end_headers()
                    with open(resolved, "rb") as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
            except Exception:
                return self.sendj({"error": "文件读取失败"}, 500)
            return

        # ---- Timeline edit: GET /api/jobs/<jid>/edit ----
        # Must be matched BEFORE the generic /api/jobs/<jid> block so jid is
        # parsed correctly and no upstream Agnes polling is triggered.
        edit_match = re.match(r"^/api/jobs/([^/]+)/edit$", p)
        if edit_match:
            return self._get_timeline_edit(edit_match.group(1))

        if p.startswith("/api/jobs/"):
            jid = p.rsplit("/", 1)[-1]
            # Signed short-lived playback URL (Bearer only, merged long videos).
            if p.endswith("/playlink"):
                jid = p.rsplit("/playlink", 1)[0].rsplit("/", 1)[-1]
                pl_q = parse_qs(urlparse(self.path).query)
                pl_disp = (pl_q.get("disposition") or ["inline"])[0]
                return self._handle_playlink(jid, disposition=pl_disp)
            jobs = jobs_load()
            j = jobs.get(jid)
            if not j:
                return self.sendj({"error": "找不到任务"}, 404)

            # ---- Long-video parent: one cached/adaptive segment poll per GET ----
            if j.get("long"):
                if (j.get("execution_v2") or {}).get("engine") == "p4":
                    return self.sendj(j)
                token = cfg().get("token", "")
                if not token:
                    return self.sendj({"error": "请先在设置页保存 Agnes 上游 API Key"}, 400)
                model_name = j.get("model") or "agnes-video-v2.0"
                poll_now = time.time()
                segs = j.get("segments", [])
                poll_lock_acquired = _video_poll_lock.acquire(False)
                polled_indices = set()
                try:
                    if poll_lock_acquired:
                        for i, seg in enumerate(segs):
                            vid = seg.get("video_id")
                            if not vid:
                                continue
                            current_status = seg.get("status")
                            if current_status in ("succeeded", "failed", "canceled"):
                                continue
                            next_poll_at = float(seg.get("next_poll_at") or 0)
                            if next_poll_at > poll_now:
                                continue
                            # One upstream status request at most per GET.
                            polled_indices.add(i)
                            try:
                                _, live = call(
                                    "GET",
                                    "https://apihub.agnes-ai.cn/agnesapi?video_id=" + quote(vid) + "&model_name=" + quote(model_name),
                                    token)
                                safe_live = {k: v for k, v in live.items()
                                             if k in ("status", "progress", "url", "message", "error_code")}
                                updated = normalize(seg, safe_live)
                                for k, v in updated.items():
                                    if k in ("status", "progress", "url", "message", "error_code"):
                                        seg[k] = v
                                if seg.get("url"):
                                    seg["video_url"] = seg.get("url")
                                seg["poll_attempts"] = int(seg.get("poll_attempts", 0)) + 1
                                if seg.get("status") in ("queued", "processing"):
                                    delay = min(10 * (2 ** min(seg["poll_attempts"] - 1, 3)), 60)
                                    seg["next_poll_at"] = int(poll_now + delay)
                                    seg.pop("last_poll_error", None)
                                else:
                                    seg.pop("next_poll_at", None)
                                    seg.pop("last_poll_error", None)
                            except Exception:
                                seg["poll_attempts"] = int(seg.get("poll_attempts", 0)) + 1
                                delay = min(10 * (2 ** min(seg["poll_attempts"] - 1, 3)), 60)
                                seg["next_poll_at"] = int(poll_now + delay)
                                seg["last_poll_error"] = "状态查询暂时失败，将自动重试"
                            # Do not poll a second segment in this GET, even
                            # when the first segment query failed.
                            break
                    latest = _persist_long_video_poll_updates(jid, j, segs, polled_indices)
                finally:
                    if poll_lock_acquired:
                        _video_poll_lock.release()
                return self.sendj(latest)

            # ---- Short-video / single segment: existing behavior ----
            if _is_cogvideox_job(j):
                zhipu_key = cogvideox_backend.get_zhipu_api_key(cfg())
                if not zhipu_key:
                    return self.sendj({"error": "缺少 ZHIPU_API_KEY"}, 400)
                vid = j.get("video_id") or jid
                try:
                    info = cogvideox_backend.query_cogvideox_task(
                        task_id=vid,
                        api_key=zhipu_key,
                        base_url=cogvideox_backend.get_zhipu_base_url(cfg()),
                    )
                    j = _cogvideox_apply_poll_to_job(j, info)
                    with _jobs_lock:
                        jobs = jobs_load()
                        jobs[jid] = j
                        jobs_save(jobs)
                    return self.sendj(j)
                except Exception as exc:
                    return self.sendj({"error": f"CogVideoX 状态查询失败: {exc}"}, 502)

            token = cfg().get("token", "")
            if not token:
                return self.sendj({"error": "请先在设置页保存 Agnes 上游 API Key"}, 400)
            vid = j.get("video_id") or jid
            model_name = j.get("model") or "agnes-video-v2.0"
            try:
                _, live = call("GET", "https://apihub.agnes-ai.cn/agnesapi?video_id=" + quote(vid) + "&model_name=" + quote(model_name), token)
                j = normalize(j, live)
                # Strip any unexpected keys from the live response that might be sensitive
                safe_live = {k: v for k, v in live.items() if k in ("status", "progress", "url", "message", "error_code")}
                j = normalize({k: v for k, v in j.items() if k != "created_response"}, safe_live)
                if j.get("url"):
                    j["video_url"] = j.get("url")
                if j.get("status") == "succeeded" and j.get("video_url"):
                    j["output_url"] = j["video_url"]
                with _jobs_lock:
                    jobs = jobs_load()
                    jobs[jid] = j
                    jobs_save(jobs)
                return self.sendj(j)
            except Exception:
                return self.sendj({"error": "状态查询失败，请稍后重试"}, 502)

        # ---- Secure MP4 download: GET /api/download/<filename> ----
        if p.startswith("/api/download/"):
            filename = p[len("/api/download/"):].split("?", 1)[0]
            if not filename or not filename.endswith(".mp4") or "/" in filename or ".." in filename:
                return self.sendj({"error": "非法文件名"}, 400)
            safe_path = OUT / filename
            try:
                resolved = safe_path.resolve()
                out_resolved = OUT.resolve()
                if hasattr(resolved, "is_relative_to"):
                    inside = resolved.is_relative_to(out_resolved)
                else:
                    inside = str(resolved).startswith(str(out_resolved))
                if not inside or not resolved.is_file():
                    return self.sendj({"error": "文件不存在"}, 404)
            except Exception:
                return self.sendj({"error": "文件不存在"}, 404)

            try:
                fsize = resolved.stat().st_size
                action, start, end = _mp4_range_plan(self.headers.get("Range", ""), fsize)
                if action == "unsatisfiable":
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % fsize)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                # disposition is fixed at auth time: Bearer -> inline (unchanged);
                # signed URL -> the value bound into its signature (whitelisted).
                disp_mode = getattr(self, "_verified_disposition", "inline")
                if disp_mode not in PLAY_DISPOSITIONS:
                    disp_mode = "inline"
                # Build the header via the shared safe generator so the
                # sanitized basename + RFC 5987 encoding is used and no raw
                # user value (incl. CRLF/NUL) reaches the header.
                disposition = _safe_content_disposition(filename, disp_mode)
                if action == "partial":
                    length = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, fsize))
                    self.send_header("Content-Length", str(length))
                    self.send_header("Content-Disposition", disposition)
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.end_headers()
                    with open(resolved, "rb") as f:
                        f.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = f.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(fsize))
                    self.send_header("Content-Disposition", disposition)
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.end_headers()
                    with open(resolved, "rb") as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
            except Exception:
                return self.sendj({"error": "文件读取失败"}, 500)
            return

        return self.sendj({"error": "not found"}, 404)

    def do_HEAD(self):
        """HEAD metadata probes for the local short-video proxy and downloads."""
        p = urlparse(self.path).path

        # HEAD /api/jobs/<jid>/proxy mirrors the full-resource GET headers,
        # but never writes a body and deliberately ignores Range.  Keep the
        # same Bearer auth, URL allowlist, size cap, and cache path as GET.
        proxy_match = re.match(r"^/api/jobs/([^/]+)/proxy$", p)
        if proxy_match:
            if not self._require_proxy_auth(proxy_match.group(1)):
                return
            proxy_jid = proxy_match.group(1)
            j = jobs_load().get(proxy_jid)
            if not j:
                return self.sendj({"error": "找不到任务"}, 404)
            src_url = j.get("video_url") or j.get("url") or j.get("output_url")
            if not src_url:
                return self.sendj({"error": "任务尚无可播放视频 URL"}, 404)
            if j.get("long"):
                return self.sendj({"error": "长视频请使用合并输出或片段缓存"}, 400)
            cog_provider = "cogvideox-flash" if _is_cogvideox_job(j) else None
            if not _is_allowed_video_source(src_url, job=j):
                return self.sendj({"error": "视频源不在白名单内"}, 400)

            proxy_cache = _proxy_cache_path(proxy_jid)
            lock = _seg_cache_lock(proxy_jid, -1)
            with lock:
                cache_hit = (
                    proxy_cache.is_file()
                    and not proxy_cache.is_symlink()
                    and proxy_cache.stat().st_size > 0
                )
                if not cache_hit:
                    proxy_cache.parent.mkdir(parents=True, exist_ok=True)
                    dl_kwargs = {"max_bytes": PROXY_CACHE_MAX_BYTES}
                    if cog_provider:
                        dl_kwargs["provider"] = cog_provider
                    dl = download_segment_limited(str(src_url), proxy_cache, **dl_kwargs)
                    if not dl["ok"]:
                        part = proxy_cache.with_suffix(".part")
                        if part.exists():
                            part.unlink(missing_ok=True)
                        if dl.get("error") == "download exceeds max size":
                            return self.sendj({"error": "视频文件超过缓存上限"}, 400)
                        return self.sendj({"error": "视频下载失败，请稍后重试"}, 502)
            try:
                resolved = proxy_cache.resolve()
                out_resolved = OUT.resolve()
                if (not resolved.is_relative_to(out_resolved)
                        or not resolved.is_file()):
                    return self.sendj({"error": "缓存文件不存在"}, 404)
                fsize = resolved.stat().st_size
                if fsize <= 0:
                    return self.sendj({"error": "缓存文件为空"}, 500)
                disposition = 'inline; filename="%s.mp4"' % re.sub(
                    r"[^A-Za-z0-9_.-]", "_", proxy_jid)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(fsize))
                self.send_header("Content-Disposition", disposition)
                self.end_headers()
            except Exception:
                return self.sendj({"error": "文件读取失败"}, 500)
            return

        if not p.startswith("/api/download/"):
            # Other routes keep their existing (501) HEAD behavior.
            self.send_response(501)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if not self._require_download_auth():
            return

        filename = p[len("/api/download/"):].split("?", 1)[0]
        if not filename or not filename.endswith(".mp4") or "/" in filename or ".." in filename:
            return self.sendj({"error": "非法文件名"}, 400)
        safe_path = OUT / filename
        try:
            resolved = safe_path.resolve()
            out_resolved = OUT.resolve()
            if hasattr(resolved, "is_relative_to"):
                inside = resolved.is_relative_to(out_resolved)
            else:
                inside = str(resolved).startswith(str(out_resolved))
            if not inside or not resolved.is_file():
                return self.sendj({"error": "文件不存在"}, 404)
        except Exception:
            return self.sendj({"error": "文件不存在"}, 404)

        try:
            fsize = resolved.stat().st_size
        except OSError:
            return self.sendj({"error": "文件读取失败"}, 500)
        # disposition is fixed at auth time exactly as in the GET path.
        disp_mode = getattr(self, "_verified_disposition", "inline")
        if disp_mode not in PLAY_DISPOSITIONS:
            disp_mode = "inline"
        disposition = _safe_content_disposition(filename, disp_mode)

        # HEAD: full-GET 200 resource headers, but never send a body and
        # ignore any Range header (the resource is always reported whole).
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(fsize))
        self.send_header("Content-Disposition", disposition)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        # No body written on purpose.

    def do_POST(self):
        p = urlparse(self.path).path
        # All /api/ POST routes require authentication. The only exception is
        # a fixed, loopback-only MCP capability for ordinary /api/jobs submits.
        mcp_video_submit = p == "/api/jobs" and self._mcp_video_submit_ok()
        if p.startswith("/api/") and not mcp_video_submit:
            if not self._require_auth():
                return
        try:
            d = self.body()
        except Exception:
            return self.sendj({"error": "请求格式无效"}, 400)
        if mcp_video_submit:
            required = {"prompt", "model", "target_seconds", "execution_engine"}
            if not isinstance(d, dict) or set(d) != required:
                return self.sendj({"error": "MCP 视频提交字段不符合固定契约"}, 400)
            prompt = d.get("prompt")
            seconds = d.get("target_seconds")
            if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 12000
                    or isinstance(seconds, bool) or seconds not in (30, 60)
                    or d.get("model") not in ("agnes-video-2.5-flash", "agnes-video-2.5")
                    or d.get("execution_engine") != "legacy"):
                return self.sendj({"error": "MCP 视频提交参数不符合普通长视频限制"}, 400)

        roi_save_match = re.fullmatch(r"/api/jobs/([A-Za-z0-9_.-]{1,80})/director-quality/roi-manifest/(\d{1,2})", p)
        if roi_save_match:
            try:
                with _jobs_lock:
                    result = shot_roi_workbench_api.save_roi_manifest(
                        DATA, jobs_load(), roi_save_match.group(1), int(roi_save_match.group(2)),
                        d.get("manifest"), d.get("expected_previous_sha256", ""))
                return self.sendj(result, 201)
            except shot_roi_workbench_api.ROIWorkbenchError as exc:
                return self.sendj({"error": exc.code}, exc.status)

        if p == "/api/config":
            if "video_p4_canary_enabled" in d and not isinstance(d["video_p4_canary_enabled"], bool):
                return self.sendj({"error": "video_p4_canary_enabled 必须是布尔值"}, 400)
            if "ai_director_p5_shadow_enabled" in d and not isinstance(d["ai_director_p5_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p5_shadow_enabled 必须是布尔值"}, 400)
            if "ai_director_p6_shadow_enabled" in d and not isinstance(d["ai_director_p6_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p6_shadow_enabled 必须是布尔值"}, 400)
            if "ai_director_p6_1_shadow_enabled" in d and not isinstance(d["ai_director_p6_1_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p6_1_shadow_enabled 必须是布尔值"}, 400)
            if "ai_director_p6_2_shadow_enabled" in d and not isinstance(d["ai_director_p6_2_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p6_2_shadow_enabled 必须是布尔值"}, 400)
            if "ai_director_p7_v2_shadow_enabled" in d and not isinstance(d["ai_director_p7_v2_shadow_enabled"], bool):
                return self.sendj({"error": "ai_director_p7_v2_shadow_enabled 必须是布尔值"}, 400)
            def persist_config_update():
                current = cfg()
                if d.get("token"):
                    current["token"] = str(d["token"]).strip()
                if "video_p4_canary_enabled" in d:
                    current["video_p4_canary_enabled"] = d["video_p4_canary_enabled"]
                if "ai_director_p5_shadow_enabled" in d:
                    current["ai_director_p5_shadow_enabled"] = d["ai_director_p5_shadow_enabled"]
                if "ai_director_p6_shadow_enabled" in d:
                    current["ai_director_p6_shadow_enabled"] = d["ai_director_p6_shadow_enabled"]
                if "ai_director_p6_1_shadow_enabled" in d:
                    current["ai_director_p6_1_shadow_enabled"] = d["ai_director_p6_1_shadow_enabled"]
                if "ai_director_p6_2_shadow_enabled" in d:
                    current["ai_director_p6_2_shadow_enabled"] = d["ai_director_p6_2_shadow_enabled"]
                if "ai_director_p7_v2_shadow_enabled" in d:
                    current["ai_director_p7_v2_shadow_enabled"] = d["ai_director_p7_v2_shadow_enabled"]
                savecfg(current)
                return current
            # A canary switch write is serialized against any active P4 worker
            # cycle. Turning it off cannot race past the final create check.
            if "video_p4_canary_enabled" in d:
                c = _p4_bridge().update_config_exclusively(persist_config_update)
            else:
                c = persist_config_update()
            _p4_execution_wake.set()
            return self.sendj({"ok": True, "token_set": bool(c.get("token")),
                               "video_p4_canary_enabled": c.get("video_p4_canary_enabled") is True,
                               "ai_director_p5_shadow_enabled": c.get("ai_director_p5_shadow_enabled") is True,
                               "ai_director_p6_shadow_enabled": c.get("ai_director_p6_shadow_enabled") is True,
                               "ai_director_p6_1_shadow_enabled": c.get("ai_director_p6_1_shadow_enabled") is True,
                               "ai_director_p6_2_shadow_enabled": c.get("ai_director_p6_2_shadow_enabled") is True,
                               "ai_director_p7_v2_shadow_enabled": c.get("ai_director_p7_v2_shadow_enabled", True) is not False})

        if p == "/api/test":
            token = cfg().get("token", "")
            if not token:
                return self.sendj({"error": "尚未保存 Agnes 上游 API Key"}, 400)
            try:
                status, _ = call("GET", "https://apihub.agnes-ai.cn/v1/models", token, timeout=30)
                return self.sendj({"ok": True, "http_status": status, "message": "API 认证请求成功"})
            except Exception:
                return self.sendj({"error": "API 认证请求失败，请检查上游 API Key"}, 502)



        if p == "/api/ai-director/plan":
            if _ai_director_is_frozen():
                return self.sendj({"error": "AI 导演已冻结下线", "code": "AI_DIRECTOR_FROZEN"}, 503)
            if not cfg().get("token", ""):
                return self.sendj({"error": "请先配置 Agnes 上游 API Key"}, 400)
            try:
                prompt = str(d.get("prompt") or "").strip()
                target_seconds = int(d.get("target_seconds"))
                model = str(d.get("model") or "agnes-video-2.5-flash")
                characters = d.get("characters") if isinstance(d.get("characters"), list) else []
                task = ai_director_task_store.create_task(
                    DATA, get_bearer_token(self.headers), prompt, target_seconds,
                    model, characters=characters,
                    client_request_id=str(d.get("client_request_id") or ""),
                    director_ir_contract_version=_new_ai_director_ir_contract_version())
                _ai_director_task_wake.set()
                return self.sendj({
                    "task_id": task["task_id"], "state": "queued",
                    "director_ir_contract_version": task.get("director_ir_contract_version", _NEW_AI_DIRECTOR_IR_CONTRACT_VERSION),
                    "p7_v2_validation": ("shadow_only" if task.get("director_ir_contract_version", 1) == 2 else "disabled_v1"),
                    "created_at": task["created_at"], "poll_after_ms": 2000,
                    "message": "策划任务已进入队列；可关闭页面，稍后使用任务编号恢复查看",
                    "video_tasks_created": 0, "video_quota_used_seconds": 0,
                }, 202)
            except ai_director_task_store.TaskStoreError as exc:
                status = 429 if str(exc) == "queue_full" else (409 if str(exc) == "client_request_conflict" else 400)
                message = ("当前策划队列已满，请等待已有任务完成" if status == 429 else
                           "请求编号已用于不同的策划内容；请重新点击策划" if status == 409 else
                           "策划任务参数无效：" + str(exc))
                return self.sendj({"error": message, "video_tasks_created": 0}, status)
            except (TypeError, ValueError) as exc:
                return self.sendj({"error": str(exc)[:300] or "导演策划参数无效"}, 400)

        if p == "/api/storyboard/plan":
            if _ai_director_is_frozen():
                return self.sendj({"error": "AI 导演已冻结下线", "code": "AI_DIRECTOR_FROZEN"}, 503)
            token = cfg().get("token", "")
            if not token:
                return self.sendj({"error": "请先配置 Agnes 上游 API Key"}, 400)
            try:
                prompt = str(d.get("prompt") or "").strip()
                target_seconds = int(d.get("target_seconds"))
                model = str(d.get("model") or "agnes-video-2.5-flash")
                characters = d.get("characters") if isinstance(d.get("characters"), list) else []
                plan = storyboard_director.create_plan(
                    prompt, target_seconds, model, token, call, characters)
                _write_director_audit(plan, model=model, outcome="completed")
                return self.sendj({"storyboard": plan, "video_tasks_created": 0,
                                   "message": "导演方案已生成；尚未创建视频任务"})
            except storyboard_director.StoryboardPlanError as exc:
                _write_director_audit({}, model=model if "model" in locals() else "",
                                      outcome="failed", error_code="storyboard_plan_error")
                return self.sendj({"error": str(exc)}, 422)
            except (TypeError, ValueError):
                _write_director_audit({}, model=model if "model" in locals() else "",
                                      outcome="failed", error_code="invalid_parameters")
                return self.sendj({"error": "导演策划参数无效"}, 400)
            except Exception:
                _write_director_audit({}, model=model if "model" in locals() else "",
                                      outcome="failed", error_code="upstream_or_internal_error")
                return self.sendj({"error": "AI 导演请求失败；未创建视频任务，请稍后重试"}, 502)
        # ---- Record a human review note without bypassing any quality gate ----
        qa_note_match = re.fullmatch(r"/api/jobs/([^/]+)/director-quality/review-note", p)
        if qa_note_match:
            qa_jid = qa_note_match.group(1)
            note = str(d.get("note") or "").strip()
            try:
                segment_index = int(d.get("segment_index"))
            except (TypeError, ValueError):
                return self.sendj({"error": "必须指定需要复核的分段"}, 400)
            if not 10 <= len(note) <= 300:
                return self.sendj({"error": "复核说明必须为 10–300 个字符"}, 400)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get(qa_jid)
                if not parent or int(parent.get("director_quality_mode") or 0) < 2:
                    return self.sendj({"error": "找不到第三阶段导演任务"}, 404)
                record = (((parent.get("director_quality") or {}).get("segments") or {}).get(str(segment_index)))
                if not isinstance(record, dict) or record.get("status") not in ("review", "uncertain", "fail"):
                    return self.sendj({"error": "该分段当前没有待复核的质检结果"}, 409)
                notes = record.setdefault("human_review_notes", [])
                notes.append({"at": int(time.time()), "note": note})
                record["human_review_notes"] = notes[-10:]
                jobs[qa_jid] = parent; jobs_save(jobs); result = copy.deepcopy(parent)
            return self.sendj(result, 202)

        # ---- One additional compact QA attempt after a proven token-limit truncation ----
        compact_retry_match = re.fullmatch(r"/api/jobs/([^/]+)/director-quality/retry-truncated-once", p)
        if compact_retry_match:
            jid = compact_retry_match.group(1)
            if jid != "lv_1795354976608":
                return self.sendj({"error": "该单次 QA 重试入口未授权此任务"}, 404)
            if d.get("segment_index") != 1 or d.get("confirm_scope") != "ONE_COMPACT_QA_CALL_NO_VIDEO_CREATE":
                return self.sendj({"error": "必须明确确认仅对第2段进行一次紧凑 QA，不创建视频"}, 400)
            if not _ai_director_is_frozen():
                return self.sendj({"error": "AI Director 冻结标记不存在；拒绝重审"}, 409)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get(jid)
                if (not isinstance(parent, dict) or not _controlled_manual_resume_enabled(parent)
                        or parent.get("manual_merge_required") is not True
                        or parent.get("status") != "failed"):
                    return self.sendj({"error": "任务不在受控手动合并续作状态"}, 409)
                qa = parent.get("director_quality") or {}
                records = qa.get("segments") or {}; rec = records.get("1") or {}
                segs = parent.get("segments") or []
                seg1 = next((x for x in segs if int(x.get("index", -1)) == 1), None)
                seg2 = next((x for x in segs if int(x.get("index", -1)) == 2), None)
                attempts = (parent.get("controlled_manual_resume") or {}).get("qa_retry_attempts") or {}
                if (qa.get("status") != "uncertain" or qa.get("delivery_blocked") is not True
                        or not isinstance(rec, dict) or rec.get("status") != "uncertain"
                        or rec.get("execution_error_kind") != "response_truncated"
                        or rec.get("execution_failure_code") != "output_truncated"
                        or rec.get("execution_finish_reason") != "length"
                        or rec.get("execution_completion_tokens") != 3000
                        or not seg1 or seg1.get("status") != "succeeded" or not seg1.get("video_id")
                        or not (seg1.get("url") or seg1.get("video_url"))
                        or not seg2 or seg2.get("status") != "pending_manual_approval" or seg2.get("video_id")
                        or attempts.get("1", 0) >= 1):
                    return self.sendj({"error": "第2段不满足唯一允许的截断重审条件；未修改任务"}, 409)
                try:
                    cache = _director_quality_segment_cache_path(jid, seg1, require_local=True)
                    digest = hashlib.sha256()
                    with cache.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
                    current_sha = digest.hexdigest()
                except Exception:
                    return self.sendj({"error": "第2段现有本地视频缓存不可用；未下载替代文件"}, 409)
                manifest = rec.get("evidence_manifest") or {}
                if manifest.get("video_sha256") != current_sha:
                    return self.sendj({"error": "第2段视频哈希与截断审核证据不一致；拒绝重审"}, 409)
                now = int(time.time())
                seg1.setdefault("controlled_qa_retry_history", []).append({
                    "at": now, "attempt": 1, "reason": "finish_reason=length; completion_tokens=3000",
                    "previous_evidence_video_sha256": current_sha,
                    "previous_sample_frame_count": len(rec.get("evidence_frames") or [])})
                (parent.setdefault("controlled_manual_resume", {}).setdefault("qa_retry_attempts", {}))["1"] = 1
                rec["status"] = "queued"; rec["queued_at"] = now
                rec["retry_mode"] = "compact_output_single_call"
                rec["human_review_required"] = True; rec["delivery_blocked"] = True
                qa.update({"status": "running", "delivery_blocked": True,
                           "human_review_required": True, "last_compact_retry_at": now})
                parent["director_quality"] = qa
                parent["status"] = "processing"; parent["merge_status"] = "quality_review"
                parent.pop("merge_error", None); parent["updated_at"] = now
                jobs[jid] = parent; jobs_save(jobs)
            _director_quality_wake.set()
            return self.sendj({"ok": True, "review_only": True, "segment_index": 1,
                "compact_output": True, "provider_calls_max": 1,
                "video_create_calls": 0, "automatic_adjudication": False,
                "automatic_video_retry": False, "automatic_merge": False,
                "message": "第2段唯一一次紧凑 QA 已排队；使用原视频本地缓存，不提交视频生成"}, 202)

        # ---- One-time controlled continuation for the explicitly approved legacy task ----
        controlled_resume_match = re.fullmatch(r"/api/jobs/([^/]+)/controlled-resume", p)
        if controlled_resume_match:
            jid = controlled_resume_match.group(1)
            if jid != "lv_1795354976608":
                return self.sendj({"error": "该受控恢复入口未授权此任务"}, 404)
            if not _ai_director_is_frozen():
                return self.sendj({"error": "AI Director 冻结标记不存在；拒绝恢复"}, 409)
            if d.get("accept_segment_index") != 0 or d.get("confirm_scope") != "ACCEPT_SEGMENT_0_CREATE_SEGMENT_1_ONLY":
                return self.sendj({"error": "必须明确确认仅接受第1段并创建第2段"}, 400)
            note = str(d.get("note") or "").strip()
            if not 10 <= len(note) <= 300:
                return self.sendj({"error": "人工接受说明必须为 10–300 个字符"}, 400)
            ev = DATA / "director_quality_evidence" / jid / "seg_00" / "qa_only_strict_20261122_231238_504204" / "human_review_evidence_note.json"
            if ev.is_symlink() or not ev.is_file():
                return self.sendj({"error": "缺少第1段人工复核证据记录；拒绝恢复"}, 409)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get(jid)
                if (not isinstance(parent, dict) or not parent.get("long")
                        or int(parent.get("director_quality_mode") or 0) < 2
                        or parent.get("director_quality_enabled") is not True
                        or parent.get("status") != "failed"):
                    return self.sendj({"error": "任务状态不符合受控恢复前提"}, 409)
                segs = parent.get("segments") or []
                seg0 = next((x for x in segs if int(x.get("index", -1)) == 0), None)
                seg1 = next((x for x in segs if int(x.get("index", -1)) == 1), None)
                seg2 = next((x for x in segs if int(x.get("index", -1)) == 2), None)
                records = ((parent.get("director_quality") or {}).get("segments") or {})
                rec0 = records.get("0")
                if (len(segs) != 3 or not seg0 or seg0.get("status") != "succeeded"
                        or not seg0.get("video_id") or not (seg0.get("url") or seg0.get("video_url"))
                        or not isinstance(rec0, dict) or rec0.get("status") != "uncertain"
                        or not seg1 or seg1.get("status") != "pending_manual_approval" or seg1.get("video_id")
                        or not seg2 or seg2.get("status") != "pending_manual_approval" or seg2.get("video_id")
                        or any(x.get("video_id") for x in segs[1:])):
                    return self.sendj({"error": "分段或质检状态已变化；未修改任何记录"}, 409)
                if parent.get("controlled_manual_resume") or parent.get("manual_merge_required"):
                    return self.sendj({"error": "该任务已经进入受控恢复流程"}, 409)
                now = int(time.time())
                rec0.update({"status": "human_approved", "human_approved": True,
                    "human_approved_at": now, "approval_note": note,
                    "approval_scope": "仅接受第1段作为叙事衔接依据；不代表全部 QA 检查通过",
                    "human_review_required": False, "delivery_blocked": False})
                qa = parent.setdefault("director_quality", {"schema_version": 2, "segments": {}})
                qa["segments"] = records
                qa.update({"status": "running", "human_review_required": False,
                           "delivery_blocked": False, "last_human_approval_at": now})
                qa.pop("error", None)
                parent["controlled_manual_resume"] = {
                    "version": 1, "enabled": True, "created_at": now,
                    "accepted_segment_index": 0, "accepted_by": "explicit_user_approval",
                    "single_visual_review_call_per_new_segment": True,
                    "automatic_adjudication": False, "automatic_video_retry": False,
                    "automatic_merge": False, "manual_merge_required": True,
                    "scope": "only_create_segment_1_then_release_segment_2_after_segment_1_QA_pass"}
                parent["manual_merge_required"] = True
                parent["status"] = "processing"; parent["merge_status"] = "quality_review"
                parent.pop("merge_error", None); parent.pop("merge_queued_at", None)
                if not _controlled_manual_queue_next(parent, 0, "用户接受第1段为衔接依据；仅释放第2段创建"):
                    return self.sendj({"error": "第2段未能安全进入单段队列；任务未保存"}, 409)
                parent["updated_at"] = now; jobs[jid] = parent; jobs_save(jobs)
            _video_scheduler_wake.set()
            return self.sendj({"ok": True, "controlled_resume": True,
                "accepted_segment": 0, "queued_segment": 1, "held_segment": 2,
                "automatic_adjudication": False, "automatic_video_retry": False,
                "automatic_merge": False,
                "message": "仅第2段已进入创建队列；第3段仍暂停，最终合并需人工启动"}, 202)

        # ---- Exact-task, continuity-only acceptance of a failed segment ----
        continuity_accept_match = re.fullmatch(r"/api/jobs/([^/]+)/director-quality/accept-continuity-only", p)
        if continuity_accept_match:
            jid = continuity_accept_match.group(1)
            if jid != "lv_1795354976608":
                return self.sendj({"error": "该叙事衔接接受入口未授权此任务"}, 404)
            if (d.get("segment_index") != 1
                    or d.get("confirm_scope") != "ACCEPT_SEGMENT_1_AS_CONTINUITY_ONLY_RELEASE_SEGMENT_2"):
                return self.sendj({"error": "必须明确确认仅接受第2段为叙事衔接依据并释放第3段"}, 400)
            note = str(d.get("note") or "").strip()
            if not 10 <= len(note) <= 300:
                return self.sendj({"error": "叙事衔接接受说明必须为 10–300 个字符"}, 400)
            if not _ai_director_is_frozen():
                return self.sendj({"error": "AI Director 冻结标记不存在；拒绝继续"}, 409)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get(jid)
                if (not isinstance(parent, dict) or parent.get("id") != jid
                        or not parent.get("long") or parent.get("director_quality_enabled") is not True
                        or int(parent.get("director_quality_mode") or 0) < 2
                        or parent.get("status") != "failed" or parent.get("merge_status") != "failed"
                        or parent.get("manual_merge_required") is not True):
                    return self.sendj({"error": "任务不在预期的受控人工合并阻断状态；未修改"}, 409)
                state = parent.get("controlled_manual_resume") or {}
                if (not _controlled_manual_resume_enabled(parent)
                        or state.get("manual_merge_required") is not True
                        or state.get("automatic_adjudication") is not False
                        or state.get("automatic_video_retry") is not False
                        or state.get("automatic_merge") is not False):
                    return self.sendj({"error": "受控续作安全旗标不完整；未修改"}, 409)
                segs = parent.get("segments") or []
                seg0 = next((x for x in segs if int(x.get("index", -1)) == 0), None)
                seg1 = next((x for x in segs if int(x.get("index", -1)) == 1), None)
                seg2 = next((x for x in segs if int(x.get("index", -1)) == 2), None)
                qa = parent.get("director_quality") or {}
                records = qa.get("segments") or {}
                rec0 = records.get("0") or {}; rec1 = records.get("1") or {}
                attempts = state.get("qa_retry_attempts") or {}
                if (len(segs) != 3 or not seg0 or seg0.get("status") != "succeeded"
                        or rec0.get("status") != "human_approved"
                        or not seg1 or seg1.get("status") != "succeeded"
                        or seg1.get("video_id") != "task_NDPT0wScK3UQCVr4ZggsxdP4LJMAKCPp"
                        or int(seg1.get("create_attempts") or 0) != 1
                        or not (seg1.get("url") or seg1.get("video_url"))
                        or not seg2 or seg2.get("status") != "pending_manual_approval"
                        or seg2.get("video_id") or int(seg2.get("create_attempts") or 0) != 0
                        or int(seg2.get("auto_create_attempts") or 0) != 0
                        or not isinstance(rec1, dict) or rec1.get("status") != "fail"
                        or rec1.get("review_passes") != 1
                        or rec1.get("controlled_manual_review") is not True
                        or rec1.get("additional_adjudication") is not False
                        or rec1.get("automatic_video_retry") is not False
                        or rec1.get("auto_retry_eligible") is not False
                        or attempts.get("1") != 1
                        or state.get("continuity_only_acceptances", {}).get("1")):
                    return self.sendj({"error": "第2段人工衔接接受前提不满足或已经处理；未修改任务"}, 409)
                try:
                    cache = _director_quality_segment_cache_path(jid, seg1, require_local=True)
                    digest = hashlib.sha256()
                    with cache.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    current_sha = digest.hexdigest()
                except Exception:
                    return self.sendj({"error": "第2段原视频本地缓存不可用；拒绝接受"}, 409)
                manifest = rec1.get("evidence_manifest") or {}
                if manifest.get("video_sha256") != current_sha:
                    return self.sendj({"error": "第2段原视频哈希与 QA 证据不一致；拒绝接受"}, 409)
                now = int(time.time())
                # Keep the original negative QA result and all failed checks/evidence intact.
                rec1.update({
                    "original_qa_status": "fail",
                    "human_accepted_for_continuity_only": True,
                    "qa_verdict_preserved": "fail",
                    "status_before_continuity_acceptance": "fail",
                    "status": "human_approved",
                    "human_approved": True,
                    "human_approved_at": now,
                    "approval_note": note,
                    "approval_scope": "仅接受第2段作为第3段的叙事衔接依据；原始 QA verdict 仍为 fail，不代表动作、连续性或结尾质量检查通过；不授权返修或再次 QA",
                    "human_review_required": False,
                    "delivery_blocked": False,
                    "continuity_acceptance_video_sha256": current_sha
                })
                state.setdefault("continuity_only_acceptances", {})["1"] = {
                    "at": now, "accepted_by": "explicit_user_approval",
                    "scope": "continuity_only_release_segment_2",
                    "original_qa_verdict": "fail", "video_sha256": current_sha,
                    "note": note
                }
                state["scope"] = "segment_0_and_segment_1_accepted_for_continuity_only; release_each_next_segment_after_explicit_approval_or_single_QA_pass; final_merge_requires_manual_action"
                qa["segments"] = records
                qa.update({"status": "running", "human_review_required": True,
                           "delivery_blocked": True, "last_human_approval_at": now,
                           "last_continuity_only_acceptance_at": now})
                parent["director_quality"] = qa
                parent["controlled_manual_resume"] = state
                parent["manual_merge_required"] = True
                if not _controlled_manual_queue_next(parent, 1,
                        "用户仅接受第2段作为叙事衔接依据；原始 QA fail 保留；释放第3段"):
                    return self.sendj({"error": "第3段未能安全进入单段队列；任务未保存"}, 409)
                parent["status"] = "processing"
                parent["merge_status"] = "quality_review"
                parent.pop("merge_error", None)
                parent.pop("merge_queued_at", None)
                parent["updated_at"] = now
                jobs[jid] = parent; jobs_save(jobs)
            _video_scheduler_wake.set()
            return self.sendj({"ok": True, "continuity_only_acceptance": True,
                "accepted_segment": 1, "original_qa_verdict": "fail",
                "qa_verdict_preserved": True, "released_segment": 2,
                "video_create_calls_from_route": 0, "automatic_adjudication": False,
                "automatic_video_retry": False, "automatic_merge": False,
                "manual_merge_required": True,
                "message": "第2段仅作为叙事衔接依据被人工接受；原 QA fail 与证据保留；仅第3段进入创建队列；最终合并仍需人工启动"}, 202)

        # ---- Exact-task final-segment human evidence override; preserves original QA fail ----
        final_accept_match = re.fullmatch(r"/api/jobs/([^/]+)/director-quality/accept-final-evidence-override", p)
        if final_accept_match:
            jid = final_accept_match.group(1)
            if jid != "lv_1795354976608":
                return self.sendj({"error": "该最终分段人工证据覆盖入口未授权此任务"}, 404)
            if (d.get("segment_index") != 2
                    or d.get("confirm_scope") != "KEEP_EXISTING_SEGMENT_2_MANUAL_EVIDENCE_OVERRIDE_NO_PROVIDER_CALLS_NO_MERGE"):
                return self.sendj({"error": "必须明确确认保留第3段现有视频，仅按人工证据覆盖 QA，不调用 provider、不合并"}, 400)
            note = str(d.get("note") or "").strip()
            if not 10 <= len(note) <= 300:
                return self.sendj({"error": "人工验收说明必须为 10–300 个字符"}, 400)
            if not _ai_director_is_frozen():
                return self.sendj({"error": "AI Director 冻结标记不存在；拒绝验收"}, 409)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get(jid)
                if (not isinstance(parent, dict) or parent.get("id") != jid
                        or not parent.get("long") or parent.get("director_quality_enabled") is not True
                        or int(parent.get("director_quality_mode") or 0) < 2
                        or parent.get("status") != "failed" or parent.get("merge_status") != "failed"
                        or parent.get("manual_merge_required") is not True):
                    return self.sendj({"error": "任务不在预期的人工验收阻断状态；未修改"}, 409)
                state = parent.get("controlled_manual_resume") or {}
                if (not _controlled_manual_resume_enabled(parent)
                        or state.get("manual_merge_required") is not True
                        or state.get("automatic_adjudication") is not False
                        or state.get("automatic_video_retry") is not False
                        or state.get("automatic_merge") is not False):
                    return self.sendj({"error": "受控流程安全旗标不完整；未修改"}, 409)
                segs = parent.get("segments") or []
                seg0 = next((x for x in segs if int(x.get("index", -1)) == 0), None)
                seg1 = next((x for x in segs if int(x.get("index", -1)) == 1), None)
                seg2 = next((x for x in segs if int(x.get("index", -1)) == 2), None)
                qa = parent.get("director_quality") or {}
                records = qa.get("segments") or {}
                rec0 = records.get("0") or {}; rec1 = records.get("1") or {}; rec2 = records.get("2") or {}
                retry_attempts = state.get("qa_retry_attempts") or {}
                if (len(segs) != 3
                        or not seg0 or seg0.get("status") != "succeeded" or rec0.get("status") != "human_approved"
                        or not seg1 or seg1.get("status") != "succeeded"
                        or rec1.get("status") != "human_approved"
                        or rec1.get("original_qa_status") != "fail"
                        or rec1.get("human_accepted_for_continuity_only") is not True
                        or not seg2 or seg2.get("status") != "succeeded"
                        or seg2.get("video_id") != "task_KQ23uaBOQ8g6KmlNOInKzFOiZCnBRik0"
                        or int(seg2.get("create_attempts") or 0) != 1
                        or int(seg2.get("auto_create_attempts") or 0) != 1
                        or not isinstance(rec2, dict) or rec2.get("status") != "fail"
                        or rec2.get("review_passes") != 1
                        or rec2.get("controlled_manual_review") is not True
                        or rec2.get("additional_adjudication") is not False
                        or rec2.get("automatic_video_retry") is not False
                        or rec2.get("auto_retry_eligible") is not False
                        or retry_attempts.get("1") != 1
                        or state.get("final_evidence_overrides", {}).get("2")):
                    return self.sendj({"error": "分段状态、原始 QA 或单次调用限制不符合人工验收条件；未修改"}, 409)
                try:
                    cache = _director_quality_segment_cache_path(jid, seg2, require_local=True)
                    video_digest = hashlib.sha256()
                    with cache.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""): video_digest.update(chunk)
                    current_video_sha = video_digest.hexdigest()
                except Exception:
                    return self.sendj({"error": "第3段现有视频本地缓存不可用；拒绝验收，不下载替代文件"}, 409)
                manifest = rec2.get("evidence_manifest") or {}
                if manifest.get("video_sha256") != current_video_sha:
                    return self.sendj({"error": "第3段视频哈希与原 QA 证据不一致；拒绝验收"}, 409)
                expected_times = [0.15, 0.51, 1.52, 2.54, 3.55, 5.58, 6.59, 7.61, 8.62, 9.64, 9.94]
                samples = manifest.get("sample_times") or []
                frame_rows = rec2.get("evidence_frames") or []
                manifest_rows = manifest.get("frame_sha256") or []
                if (samples != expected_times or len(frame_rows) != 11 or len(manifest_rows) != 11
                        or not rec2.get("evidence_coverage_ok")):
                    return self.sendj({"error": "第3段必须具备完整的11帧时间戳证据；拒绝验收"}, 409)
                evidence_root = DATA / "director_quality_evidence" / jid / "seg_02"
                if evidence_root.is_symlink() or not evidence_root.is_dir():
                    return self.sendj({"error": "第3段证据目录不可用；拒绝验收"}, 409)
                manifest_by_time = {str(x.get("time_seconds")): x.get("sha256") for x in manifest_rows}
                observations = [
                    {"time_seconds": 0.15, "observation": "米色风衣女子与撑开的黄色雨伞均清晰出现，位于长椅旁"},
                    {"time_seconds": 0.51, "observation": "同一女子持同一把黄色雨伞开始向画面右侧移动"},
                    {"time_seconds": 1.52, "observation": "女子与雨伞继续向右移动，人物仍清晰可见"},
                    {"time_seconds": 2.54, "observation": "女子和雨伞到达画面最右侧区域，持续离场"},
                    {"time_seconds": 3.55, "observation": "女子在画面最右边缘部分可见，正完成离场"},
                    {"time_seconds": 5.58, "observation": "人物与雨伞已离场，站台和长椅留在画面中"},
                    {"time_seconds": 6.59, "observation": "保持无人站台空镜，符合人物已经离场"},
                    {"time_seconds": 7.61, "observation": "保持无人站台空镜，符合人物已经离场"},
                    {"time_seconds": 8.62, "observation": "保持无人站台空镜，符合人物已经离场"},
                    {"time_seconds": 9.64, "observation": "保持无人站台空镜，符合人物已经离场"},
                    {"time_seconds": 9.94, "observation": "结尾为空站台与长椅，无人物重新进入画面"}
                ]
                frame_hashes = []
                seen_times = set()
                for row in frame_rows:
                    if not isinstance(row, dict):
                        return self.sendj({"error": "第3段证据帧清单结构无效；拒绝验收"}, 409)
                    t = row.get("time_seconds")
                    filename = str(row.get("file_name") or "")
                    if (t not in expected_times or t in seen_times
                            or not re.fullmatch(r"p01_f\d{2}_t\d{6}\.jpg", filename)
                            or int(row.get("pass_index") or 0) != 1):
                        return self.sendj({"error": "第3段证据帧时间、文件名或审核轮次不匹配；拒绝验收"}, 409)
                    seen_times.add(t)
                    frame_path = evidence_root / filename
                    try:
                        resolved = frame_path.resolve(strict=True)
                        if (frame_path.is_symlink() or not resolved.is_relative_to(evidence_root.resolve())
                                or not resolved.is_file()):
                            raise OSError("unsafe frame path")
                        digest = hashlib.sha256()
                        with resolved.open("rb") as stream:
                            for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
                        actual_frame_sha = digest.hexdigest()
                    except Exception:
                        return self.sendj({"error": "第3段某张证据帧丢失或不可读取；拒绝验收"}, 409)
                    if (actual_frame_sha != row.get("sha256")
                            or actual_frame_sha != manifest_by_time.get(str(t))):
                        return self.sendj({"error": "第3段证据帧哈希不一致；拒绝验收"}, 409)
                    frame_hashes.append({"time_seconds": t, "file_name": filename, "sha256": actual_frame_sha})
                if seen_times != set(expected_times):
                    return self.sendj({"error": "第3段证据帧时间点不完整；拒绝验收"}, 409)
                now = int(time.time())
                original_summary = str(rec2.get("summary") or "")
                original_checks = copy.deepcopy(rec2.get("checks") or {})
                original_issues = copy.deepcopy(rec2.get("issues") or [])
                rec2.update({
                    "original_qa_status": "fail",
                    "qa_verdict_preserved": "fail",
                    "status_before_human_evidence_override": "fail",
                    "human_evidence_override": True,
                    "human_approved": True,
                    "human_approved_at": now,
                    "accepted_by": "explicit_user_instruction_preserve_existing_video_and_manual_review",
                    "approval_scope": "仅接受当前第3段原视频用于人工合并；原始机器 QA fail、summary、checks、issues 和11张证据帧全部保留；不是机器 QA pass，也不授权任何新的 provider 调用",
                    "approval_note": note,
                    "human_review_method": "manual_inspection_of_all_11_timestamped_evidence_frames_sha256_verified_not_full_motion_playback",
                    "human_review_observations": observations,
                    "human_review_verified_video_sha256": current_video_sha,
                    "human_review_verified_frame_sha256": frame_hashes,
                    "original_qa_summary_preserved": original_summary,
                    "original_qa_checks_preserved": original_checks,
                    "original_qa_issues_preserved": original_issues,
                    "status": "human_approved",
                    "human_review_required": False,
                    "delivery_blocked": False
                })
                override = {
                    "at": now, "accepted_by": "explicit_user_instruction_preserve_existing_video_and_manual_review",
                    "scope": "keep_existing_segment_2_video_for_manual_merge_only",
                    "original_qa_verdict": "fail", "qa_verdict_preserved": True,
                    "video_id": seg2.get("video_id"), "video_sha256": current_video_sha,
                    "sampled_frame_count": 11, "all_frame_hashes_verified": True,
                    "provider_calls": 0, "video_create_calls": 0, "additional_qa_calls": 0,
                    "merge_calls": 0, "note": note
                }
                state.setdefault("final_evidence_overrides", {})["2"] = override
                parent["controlled_manual_resume"] = state
                qa["segments"] = records
                qa.setdefault("human_review_override_history", []).append(override)
                qa.update({"status": "pass_with_warnings", "human_review_required": False,
                           "delivery_blocked": False, "human_review_override": True,
                           "human_review_override_scope": "manual_acceptance_of_existing_segment_2_video_after_all_11_timestamped_frames_verified; original QA fail retained",
                           "human_review_override_previous_status": "failed",
                           "last_human_approval_at": now, "finished_at": now})
                qa.pop("error", None)
                parent["director_quality"] = qa
                parent["status"] = "succeeded"
                parent["progress"] = 100
                parent["manual_merge_required"] = True
                parent["merge_status"] = "ready"
                parent["merge_ready_at"] = now
                parent.pop("merge_error", None)
                parent.pop("merge_queued_at", None)
                parent["updated_at"] = now
                jobs[jid] = parent; jobs_save(jobs)
            return self.sendj({"ok": True, "human_evidence_override": True,
                "segment_index": 2, "original_qa_verdict": "fail", "qa_verdict_preserved": True,
                "sampled_frames_verified": 11, "video_create_calls": 0,
                "additional_qa_calls": 0, "merge_calls": 0,
                "merge_status": "ready", "manual_merge_required": True,
                "message": "保留第3段现有视频；已按11张哈希一致的时间戳证据作人工验收；原始机器 QA fail 与检查记录完整保留；任务现已等待人工启动最终合并"}, 202)

        # ---- Human approval after reviewing director QA evidence ----
        qa_approve_match = re.fullmatch(r"/api/jobs/([^/]+)/director-quality/approve", p)
        if qa_approve_match:
            qa_jid = qa_approve_match.group(1)
            wake_create = False
            wake_merge = False
            with _jobs_lock:
                jobs = jobs_load()
                parent = jobs.get(qa_jid)
                if not parent or not parent.get("long") or not parent.get("director_quality_enabled"):
                    return self.sendj({"error": "找不到导演模式长视频任务"}, 404)
                qa = parent.get("director_quality") or {}
                if int(parent.get("director_quality_mode") or 0) >= 2:
                    note = str(d.get("note") or "").strip()
                    try:
                        segment_index = int(d.get("segment_index"))
                    except (TypeError, ValueError):
                        return self.sendj({"error": "必须指定需要复核的分段"}, 400)
                    if not 10 <= len(note) <= 300:
                        return self.sendj({"error": "复核说明必须为 10–300 个字符"}, 400)
                    records = qa.get("segments") if isinstance(qa.get("segments"), dict) else {}
                    record = records.get(str(segment_index))
                    approved_segment = next((x for x in parent.get("segments", [])
                                             if int(x.get("index", -1)) == segment_index), None)
                    if not approved_segment or approved_segment.get("status") != "succeeded":
                        return self.sendj({"error": "该分段尚未生成完成，不能人工放行"}, 409)
                    if phase3_gate.segment_gate(parent, segment_index) != "allow":
                        return self.sendj({"error": "前序分段尚未通过或人工确认，不能越过顺序门禁"}, 409)
                    if not isinstance(record, dict) or record.get("status") not in ("review", "uncertain"):
                        return self.sendj({"error": "只有 review/uncertain 分段可以人工确认；明确 fail 不可直接放行"}, 409)
                    record.update({"status": "human_approved", "human_approved": True,
                                   "human_approved_at": int(time.time()), "approval_note": note,
                                   "human_review_required": False, "delivery_blocked": False})
                    qa["segments"] = records
                    qa["last_human_approval_at"] = int(time.time())
                    qa.pop("error", None)
                    if phase3_gate.merge_gate(parent):
                        qa.update({"status": "pass", "human_review_required": False,
                                   "delivery_blocked": False, "finished_at": int(time.time())})
                        if parent.get("manual_merge_required") is True:
                            parent["merge_status"] = "ready"
                            parent["merge_ready_at"] = int(time.time())
                            parent.pop("merge_queued_at", None)
                            parent.pop("merge_error", None)
                        else:
                            parent["merge_status"] = "queued"
                            parent["merge_queued_at"] = int(time.time())
                            parent.pop("merge_error", None)
                            wake_merge = True
                    else:
                        qa.update({"status": "running", "human_review_required": False,
                                   "delivery_blocked": False})
                        parent["status"] = "processing"
                        parent["merge_status"] = "quality_review"
                        if _controlled_manual_resume_enabled(parent):
                            wake_create = _controlled_manual_queue_next(parent, segment_index,
                                "人工批准前一分段 QA；仅释放紧邻下一段")
                        else:
                            wake_create = True
                    parent["director_quality"] = qa
                    jobs[qa_jid] = parent
                    jobs_save(jobs)
                    result = copy.deepcopy(parent)
                else:
                    if qa.get("status") not in ("review", "fail"):
                        return self.sendj({"error": "当前没有待人工复核的质量审核"}, 409)
                    qa.update({"status": "pass", "human_approved": True, "human_approved_at": int(time.time()),
                               "human_review_required": False, "delivery_blocked": False,
                               "approval_note": str(d.get("note") or "人工复核后明确批准交付")[:300]})
                    parent["director_quality"] = qa
                    parent["merge_status"] = "queued"
                    parent["merge_queued_at"] = int(time.time())
                    jobs[qa_jid] = parent
                    jobs_save(jobs)
                    result = copy.deepcopy(parent)
                    wake_merge = True
            if wake_merge:
                _auto_merge_worker_wake.set()
            if wake_create:
                _video_scheduler_wake.set()
            return self.sendj(result, 202)

        # ---- Explicit visual character-consistency review queue ----
        consistency_match = re.fullmatch(r"/api/jobs/([^/]+)/consistency-check", p)
        if consistency_match:
            review_jid = consistency_match.group(1)
            jobs = jobs_load()
            parent = jobs.get(review_jid)
            if not parent or not parent.get("long"):
                return self.sendj({"error": "找不到长视频任务"}, 404)
            if not parent.get("characters"):
                return self.sendj({"error": "该长视频没有人物参考档案，请先创建带人物档案的任务"}, 400)
            if not parent.get("character_reference_assets"):
                return self.sendj({"error": "该任务没有人物参考图片，无法进行视觉身份比对"}, 400)
            if not cfg().get("token", ""):
                return self.sendj({"error": "请先配置 Agnes 上游 API Key"}, 400)
            succeeded = [x for x in parent.get("segments", [])
                         if x.get("status") == "succeeded" and (x.get("url") or x.get("video_url"))]
            if not succeeded:
                return self.sendj({"error": "暂无已完成且有视频地址的片段可供检测"}, 409)
            existing = parent.get("consistency_check") or {}
            if existing.get("status") in ("queued", "running"):
                return self.sendj({"error": "人物一致性检测已经排队或正在执行"}, 409)
            review_record = {"status": "queued", "created_at": int(time.time()),
                             "model": character_consistency_review.VISION_MODEL,
                             "segments": {}, "human_review_required": True,
                             "notice": "每个已完成片段抽取 3 帧进行视觉比较；模型结论仍需人工抽查"}
            with _jobs_lock:
                latest_jobs = jobs_load()
                latest_parent = latest_jobs.get(review_jid)
                if not latest_parent or not latest_parent.get("long"):
                    return self.sendj({"error": "找不到长视频任务"}, 404)
                current = latest_parent.get("consistency_check") or {}
                if current.get("status") in ("queued", "running"):
                    return self.sendj({"error": "人物一致性检测已经排队或正在执行"}, 409)
                latest_parent["consistency_check"] = review_record
                latest_jobs[review_jid] = latest_parent
                jobs_save(latest_jobs)
                response_parent = copy.deepcopy(latest_parent)
            _consistency_worker_wake.set()
            return self.sendj(response_parent, 202)

        # ---- Explicit per-project approval / safe pre-submit revocation ----
        p4_approval_match = re.fullmatch(r"/api/jobs/([^/]+)/execution-v2/approval", p)
        if p4_approval_match:
            p4_jid = p4_approval_match.group(1)
            approve = d.get("approve_provider_submission")
            if not isinstance(approve, bool):
                return self.sendj({"error": "approve_provider_submission 必须是布尔值"}, 400)
            if d.get("confirm_project_id") != p4_jid:
                return self.sendj({"error": "confirm_project_id 必须与目标项目 ID 完全一致"}, 400)
            if approve and cfg().get("video_p4_canary_enabled") is not True:
                return self.sendj({"error": "P4 全局 canary 开关尚未启用"}, 409)
            with _jobs_lock:
                parent = copy.deepcopy(jobs_load().get(p4_jid))
            if not isinstance(parent, dict) or (parent.get("execution_v2") or {}).get("engine") != "p4":
                return self.sendj({"error": "找不到 P4 canary 项目"}, 404)
            execution = parent.get("execution_v2") or {}
            entries = (execution.get("outbox") or {}).get("entries") or []
            if len(entries) != 1 or len(parent.get("segments") or []) != 1:
                return self.sendj({"error": "当前 Stage C 仅允许单段 canary 项目"}, 409)
            entry = entries[0]
            task_id = entry.get("queue_task_id") if isinstance(entry, dict) else None
            if approve:
                if execution.get("canary_closed") is True:
                    return self.sendj({"error": "P4 canary 项目已关闭，不能重新批准"}, 409)
                if task_id or any(x.get("video_id") for x in (parent.get("segments") or []) if isinstance(x, dict)):
                    return self.sendj({"error": "项目已有 P4 队列任务或 provider video_id，禁止重复授权创建"}, 409)
            else:
                # A queued/claimed task can be safely cancelled under the queue
                # lock. Once submitting begins, revocation is refused because
                # provider acceptance may already have happened.
                if task_id:
                    queue, _ = _p4_bridge().runtime(create=False)
                    if queue is None:
                        return self.sendj({"error": "P4 队列文件不存在，不能安全撤销"}, 409)
                    owner = _p4_bridge().owner_token(p4_jid)
                    try:
                        task = queue.get(task_id, owner)
                        if task.get("state") in ("queued", "retry_wait", "claimed"):
                            queue.cancel(task_id, owner)
                        elif task.get("state") not in ("cancelled", "succeeded", "failed"):
                            return self.sendj({"error": "任务已越过安全撤销边界；请先核对 provider 状态，不能撤销提交中任务"}, 409)
                    except Exception as exc:
                        return self.sendj({"error": "P4 撤销未完成：" + str(exc)[:160]}, 409)
            with _jobs_lock:
                jobs = jobs_load()
                latest = jobs.get(p4_jid)
                if not isinstance(latest, dict) or (latest.get("execution_v2") or {}).get("engine") != "p4":
                    return self.sendj({"error": "P4 项目状态已变化，请重新读取"}, 409)
                latest_exec = latest.get("execution_v2") or {}
                latest_exec["provider_submission_approved"] = approve
                latest_exec["approved_at"] = int(time.time()) if approve else None
                latest_exec["approval_scope"] = "one_provider_create" if approve else None
                latest["execution_v2"] = latest_exec
                latest["updated_at"] = int(time.time())
                jobs[p4_jid] = latest
                jobs_save(jobs)
            if not approve and task_id:
                _p4_bridge().reconcile_parent(p4_jid, allow_enqueue=False)
            _p4_execution_wake.set()
            return self.sendj({"ok": True, "project_id": p4_jid,
                               "provider_submission_approved": approve,
                               "message": ("P4 单次提交批准已记录；只有全局开关也开启时才会执行"
                                           if approve else "P4 提交批准已撤销；未开始提交的队列任务已安全取消")}, 200)

        # ---- Close a completed/cancelled one-project P4 canary ----
        p4_close_match = re.fullmatch(r"/api/jobs/([^/]+)/execution-v2/close", p)
        if p4_close_match:
            p4_jid = p4_close_match.group(1)
            if d.get("confirm_project_id") != p4_jid or d.get("close_canary") is not True:
                return self.sendj({"error": "必须提供匹配的 confirm_project_id 和 close_canary=true"}, 400)
            with _jobs_lock:
                parent = copy.deepcopy(jobs_load().get(p4_jid))
            if not isinstance(parent, dict) or (parent.get("execution_v2") or {}).get("engine") != "p4":
                return self.sendj({"error": "找不到 P4 canary 项目"}, 404)
            execution = parent.get("execution_v2") or {}
            entries = (execution.get("outbox") or {}).get("entries") or []
            task_id = entries[0].get("queue_task_id") if len(entries) == 1 and isinstance(entries[0], dict) else None
            if execution.get("provider_submission_approved") is True:
                return self.sendj({"error": "请先撤销项目提交批准，再关闭 canary"}, 409)
            if task_id:
                queue, _ = _p4_bridge().runtime(create=False)
                if queue is None:
                    return self.sendj({"error": "P4 队列文件不存在，不能验证终态"}, 409)
                try:
                    task = queue.get(task_id, _p4_bridge().owner_token(p4_jid))
                except Exception:
                    return self.sendj({"error": "无法读取 P4 队列终态"}, 409)
                if task.get("state") not in ("cancelled", "succeeded", "failed"):
                    return self.sendj({"error": "只有成功、明确失败或提交前取消的 canary 才能关闭；needs_review 必须先核对"}, 409)
            with _jobs_lock:
                jobs = jobs_load()
                latest = jobs.get(p4_jid)
                if not isinstance(latest, dict) or (latest.get("execution_v2") or {}).get("engine") != "p4":
                    return self.sendj({"error": "P4 项目状态已变化"}, 409)
                latest_exec = latest.get("execution_v2") or {}
                latest_exec["canary_closed"] = True
                latest_exec["closed_at"] = int(time.time())
                latest["execution_v2"] = latest_exec
                latest["updated_at"] = int(time.time())
                jobs[p4_jid] = latest
                jobs_save(jobs)
            return self.sendj({"ok": True, "project_id": p4_jid, "canary_closed": True}, 200)

        # ---- Explicit reconciliation for ambiguous P4 submissions ----
        p4_reconcile_match = re.fullmatch(r"/api/jobs/([^/]+)/execution-v2/reconcile", p)
        if p4_reconcile_match:
            p4_jid = p4_reconcile_match.group(1)
            video_id = str(d.get("provider_video_id") or "").strip()
            confirmed_not_created = d.get("confirmed_not_created") is True
            if bool(video_id) == bool(confirmed_not_created):
                return self.sendj({"error": "必须且只能提供 provider_video_id 或 confirmed_not_created=true"}, 400)
            if d.get("confirm_project_id") != p4_jid:
                return self.sendj({"error": "confirm_project_id 必须与目标项目 ID 完全一致"}, 400)
            if confirmed_not_created and d.get("confirmation") != "PROVIDER_CONFIRMED_NOT_CREATED":
                return self.sendj({"error": "确认未创建时，必须提供 PROVIDER_CONFIRMED_NOT_CREATED 明确确认词"}, 400)
            with _jobs_lock:
                parent = jobs_load().get(p4_jid)
            if not isinstance(parent, dict) or (parent.get("execution_v2") or {}).get("engine") != "p4":
                return self.sendj({"error": "找不到 P4 canary 项目"}, 404)
            entries = (parent.get("execution_v2") or {}).get("outbox", {}).get("entries") or []
            if len(entries) != 1 or not entries[0].get("queue_task_id"):
                return self.sendj({"error": "没有可供核对的 P4 队列任务"}, 409)
            queue, _ = _p4_bridge().runtime(create=False)
            if queue is None:
                return self.sendj({"error": "P4 队列文件不存在，不能安全核对"}, 409)
            try:
                result = queue.resolve_needs_review(
                    entries[0]["queue_task_id"], _p4_bridge().owner_token(p4_jid),
                    provider_video_id=video_id or None,
                    confirmed_not_created=confirmed_not_created)
            except Exception as exc:
                return self.sendj({"error": "P4 核对未完成：" + str(exc)[:160]}, 409)
            _p4_bridge().reconcile_parent(p4_jid, allow_enqueue=False)
            _p4_execution_wake.set()
            return self.sendj({"ok": True, "project_id": p4_jid,
                               "queue_state": result.get("state"),
                               "provider_video_id": result.get("provider_video_id"),
                               "resolution": result.get("resolution")}, 200)

        # ---- Retry one definitely failed, not-yet-created long-video segment ----
        retry_match = re.fullmatch(r"/api/jobs/([^/]+)/retry/(\d+)", p)
        if retry_match:
            retry_jid = retry_match.group(1)
            retry_index = int(retry_match.group(2))
            with _jobs_lock:
                jobs = jobs_load()
                parent = jobs.get(retry_jid)
                if not parent or not parent.get("long"):
                    return self.sendj({"error": "找不到长视频任务"}, 404)
                if (parent.get("execution_v2") or {}).get("engine") == "p4":
                    return self.sendj({"error": "该任务由 P4 执行队列管理，请通过 outbox 核对流程处理，不可走旧版重试入口"}, 409)
                segment = next((x for x in parent.get("segments", [])
                                if int(x.get("index", -1)) == retry_index), None)
                if segment is None:
                    return self.sendj({"error": "找不到指定分段"}, 404)
                if segment.get("video_id"):
                    return self.sendj({"error": "该分段已有 video_id，禁止重复创建"}, 409)
                if segment.get("status") != "failed":
                    return self.sendj({"error": "只有明确失败且未创建的分段才能手动重试；结果不确定的分段需要先核对"}, 409)
                segment["status"] = "pending_creation"
                segment["error"] = None
                segment["next_create_at"] = int(time.time())
                segment["auto_create_attempts"] = 0
                segment["rate_limit_attempts"] = 0
                parent["status"] = "processing"
                parent["updated_at"] = int(time.time())
                jobs[retry_jid] = parent
                jobs_save(jobs)
                response_parent = copy.deepcopy(parent)
            _video_scheduler_wake.set()
            return self.sendj(response_parent, 202)

        # ---- Timeline edit: POST /api/jobs/<jid>/edit ----
        # Matched before the /merge and /api/jobs routes; reuses the
        # request body already parsed at the top of do_POST.
        edit_post_match = re.match(r"^/api/jobs/([^/]+)/edit$", p)
        if edit_post_match:
            return self._post_timeline_edit(edit_post_match.group(1), d)

        boundary_approve_match = re.fullmatch(r"/api/jobs/([^/]+)/boundary-qa/approve", p)
        if boundary_approve_match:
            jid = boundary_approve_match.group(1)
            with _jobs_lock:
                jobs = jobs_load()
                parent = jobs.get(jid)
                if not isinstance(parent, dict) or parent.get("boundary_qa_enabled") is not True:
                    return self.sendj({"error": "找不到启用边界质检的长视频任务"}, 404)
                report = parent.get("boundary_qa") or {}
                if report.get("status") not in ("fail", "unavailable"):
                    return self.sendj({"error": "当前边界报告不需要人工覆盖"}, 409)
                fingerprint = video_boundary_qa.report_fingerprint(report)
                parent["boundary_qa_approval"] = {
                    "approved": True, "report_sha256": fingerprint,
                    "approved_at": int(time.time()),
                    "scope": "this_exact_boundary_report_only",
                }
                parent["updated_at"] = int(time.time())
                jobs[jid] = parent
                jobs_save(jobs)
            return self.sendj({"ok": True, "approved": True,
                               "scope": "this_exact_boundary_report_only",
                               "message": "仅批准当前这份边界报告继续合并；视频画面本身不会被修复"})

        # ---- One-task final delivery acceptance; retains original uncertain QA ----
        final_delivery_match = re.fullmatch(
            r"/api/jobs/lv_1795412761036/director-quality/accept-final-delivery-with-warnings", p)
        if final_delivery_match:
            if d.get("confirm_scope") != "ACCEPT_EXISTING_SEGMENTS_0_1_UNCERTAIN_FOR_FINAL_DELIVERY_NO_NEW_VIDEO_OR_QA":
                return self.sendj({"error": "确认范围不匹配；未修改任务"}, 400)
            note = str(d.get("note") or "").strip()
            if not 10 <= len(note) <= 300:
                return self.sendj({"error": "最终交付接受说明必须为 10–300 个字符"}, 400)
            with _jobs_lock:
                jobs = jobs_load(); parent = jobs.get("lv_1795412761036")
                if (not isinstance(parent, dict) or parent.get("id") != "lv_1795412761036"
                        or parent.get("long") is not True or parent.get("status") != "succeeded"
                        or parent.get("merge_status") != "quality_review"
                        or parent.get("director_quality_enabled") is not True
                        or int(parent.get("director_quality_mode") or 0) < 2):
                    return self.sendj({"error": "目标任务状态不符合最终交付接受前提；未修改"}, 409)
                segs = parent.get("segments") or []
                if (len(segs) != 3 or [x.get("video_id") for x in sorted(segs, key=lambda x: int(x.get("index", -1)))] != [
                    "task_QUP1BdNb1ePmE7YA4EBeRfeuhw2QdIAA",
                    "task_pRN1jIctOcaCNNGEFSuxlySYDsUyh3kR",
                    "task_L59CL17MjBCSRdFIy0LhtlpgJPPrWWQF"]
                    or any(x.get("status") != "succeeded" for x in segs)):
                    return self.sendj({"error": "三段视频状态或任务编号已变化；未修改"}, 409)
                qa = parent.get("director_quality") or {}
                records = qa.get("segments") or {}
                rec0, rec1, rec2 = records.get("0") or {}, records.get("1") or {}, records.get("2") or {}
                if (qa.get("status") != "pass" or qa.get("delivery_blocked") is not True
                        or qa.get("human_review_required") is not True
                        or rec0.get("status") != "human_approved"
                        or rec0.get("execution_error_kind") != "response_truncated"
                        or rec0.get("execution_failure_code") != "output_truncated"
                        or rec0.get("execution_finish_reason") != "length"
                        or rec0.get("execution_completion_tokens") != 3000
                        or rec1.get("status") != "human_approved"
                        or rec1.get("execution_error_kind") != "request_or_transport_error"
                        or rec2.get("status") != "pass"
                        or (parent.get("boundary_qa") or {}).get("status") != "pass"):
                    return self.sendj({"error": "质检记录或边界检查状态已变化；未修改"}, 409)
                # Bind this one-time decision to the exact existing local videos and QA frames.
                verified_videos = []
                verified_frames = []
                for index, rec in ((0, rec0), (1, rec1)):
                    seg = next((x for x in segs if int(x.get("index", -1)) == index), None)
                    manifest = rec.get("evidence_manifest") or {}
                    if not seg or rec.get("evidence_coverage_ok") is not False:
                        return self.sendj({"error": "原始不确定审核证据结构不符合预期；未修改"}, 409)
                    try:
                        cache = _director_quality_segment_cache_path("lv_1795412761036", seg, require_local=True)
                        digest = hashlib.sha256()
                        with cache.open("rb") as stream:
                            for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
                        video_sha = digest.hexdigest()
                    except Exception:
                        return self.sendj({"error": "现有片段本地缓存不可用；拒绝下载替代文件"}, 409)
                    if video_sha != manifest.get("video_sha256"):
                        return self.sendj({"error": "现有视频哈希与原质检证据不一致；拒绝接受"}, 409)
                    frame_rows = rec.get("evidence_frames") or []
                    manifest_rows = manifest.get("frame_sha256") or []
                    sample_times = manifest.get("sample_times") or []
                    if len(frame_rows) != 11 or len(manifest_rows) != 11 or len(sample_times) != 11 or len(set(sample_times)) != 11:
                        return self.sendj({"error": "每段必须保留完整的11张时间戳证据帧；拒绝接受"}, 409)
                    by_time = {str(row.get("time_seconds")): row.get("sha256") for row in manifest_rows if isinstance(row, dict)}
                    if len(by_time) != 11:
                        return self.sendj({"error": "审核证据清单存在重复或无效时间点；拒绝接受"}, 409)
                    base = DATA / "director_quality_evidence" / "lv_1795412761036" / ("seg_%02d" % index)
                    if DATA.is_symlink() or base.is_symlink() or not base.is_dir():
                        return self.sendj({"error": "审核证据目录不可用；拒绝接受"}, 409)
                    seen = set()
                    for row in frame_rows:
                        if not isinstance(row, dict):
                            return self.sendj({"error": "审核证据帧记录无效；拒绝接受"}, 409)
                        t = row.get("time_seconds"); filename = str(row.get("file_name") or "")
                        if (t not in sample_times or t in seen
                                or int(row.get("pass_index") or 0) != 1
                                or not re.fullmatch(r"p01_f\d{2}_t\d{6}\.jpg", filename)):
                            return self.sendj({"error": "审核证据帧时间点、名称或轮次不匹配；拒绝接受"}, 409)
                        path = base / filename
                        try:
                            resolved = path.resolve(strict=True)
                            if (path.is_symlink() or not resolved.is_relative_to(base.resolve()) or not resolved.is_file()):
                                raise OSError("unsafe evidence path")
                            raw = resolved.read_bytes()
                            frame_sha = hashlib.sha256(raw).hexdigest()
                        except Exception:
                            return self.sendj({"error": "审核证据帧丢失或无法读取；拒绝接受"}, 409)
                        if (not raw.startswith(b"\xff\xd8\xff") or len(raw) > 512 * 1024
                                or frame_sha != row.get("sha256") or frame_sha != by_time.get(str(t))):
                            return self.sendj({"error": "审核证据帧哈希或格式不匹配；拒绝接受"}, 409)
                        seen.add(t)
                        verified_frames.append({"segment": index, "time_seconds": t,
                                                "file_name": filename, "sha256": frame_sha})
                    if seen != set(sample_times):
                        return self.sendj({"error": "审核证据帧时间点不完整；拒绝接受"}, 409)
                    verified_videos.append({"segment": index, "video_id": seg.get("video_id"),
                                            "video_sha256": video_sha, "evidence_frame_count": len(frame_rows)})
                now = int(time.time())
                override = {
                    "at": now, "accepted_by": "explicit_user_approval",
                    "scope": "accept_existing_segments_0_and_1_for_final_delivery_with_warnings_only",
                    "original_qa_verdicts": {"0": "uncertain", "1": "uncertain", "2": "pass"},
                    "qa_verdicts_preserved": True, "verified_videos": verified_videos,
                    "verified_evidence_frames": len(verified_frames),
                    "video_create_calls": 0, "additional_qa_calls": 0,
                    "automatic_adjudication": False, "automatic_video_retry": False,
                    "automatic_merge": False, "manual_merge_required": True, "note": note
                }
                qa.setdefault("human_review_override_history", []).append(override)
                qa.update({"status": "pass_with_warnings", "delivery_blocked": False,
                           "human_review_required": False, "human_review_override": True,
                           "human_review_override_scope": "user_accepted_existing_uncertain_segments_0_and_1_for_final_delivery_with_warnings; original QA results retained",
                           "human_review_override_previous_status": "pass_blocked_by_human_review",
                           "last_human_approval_at": now, "finished_at": now})
                qa.pop("error", None)
                parent["director_quality"] = qa
                parent["manual_merge_required"] = True
                parent["merge_status"] = "ready"
                parent["merge_ready_at"] = now
                parent.pop("merge_error", None); parent.pop("merge_queued_at", None)
                parent["updated_at"] = now
                jobs["lv_1795412761036"] = parent
                jobs_save(jobs)
            return self.sendj({"ok": True, "human_review_override": True,
                "original_qa_verdicts_preserved": True, "qa_status": "pass_with_warnings",
                "verified_video_count": len(verified_videos), "verified_evidence_frame_count": len(verified_frames),
                "video_create_calls": 0, "additional_qa_calls": 0,
                "automatic_adjudication": False, "automatic_video_retry": False,
                "automatic_merge": False, "manual_merge_required": True,
                "message": "已记录人工接受风险；保留前两段原始 uncertain 质检与全部证据；等待单独人工启动最终合并"}, 202)

        merge_match = re.fullmatch(r"/api/jobs/([^/]+)/merge", p)
        if merge_match:
            merge_payload, merge_status = _merge_long_video_job(merge_match.group(1), auto=False)
            return self.sendj(merge_payload, merge_status)

        if p == "/api/jobs":
            token = cfg().get("token", "")
            prompt = str(d.get("prompt") or "").strip()
            if not prompt:
                return self.sendj({"error": "请输入视频描述"}, 400)
            model = d.get("model") or "agnes-video-v2.0"
            backend = str(d.get("backend") or "").strip().lower()
            if model == "cogvideox-flash" or backend == "cogvideox-flash":
                model = "cogvideox-flash"
                backend = "cogvideox-flash"
            elif model not in ("agnes-video-v2.0", "agnes-video-2.5-flash", "agnes-video-2.5"):
                return self.sendj({"error": "模型名不在当前界面允许列表中"}, 400)
            else:
                backend = "agnes"
            if backend != "cogvideox-flash" and not token:
                return self.sendj({"error": "请先在设置页保存 Agnes 上游 API Key"}, 400)
            if backend == "cogvideox-flash" and d.get("target_seconds") is not None:
                return self.sendj({"error": "CogVideoX-Flash 单次生成最长 10 秒；请勿使用长视频分段参数"}, 400)

            # ---- Long-video branch; P4 canary is a one-segment 4–12s text test only ----
            target_seconds = d.get("target_seconds")
            execution_engine = str(d.get("execution_engine") or "legacy")
            if execution_engine not in ("legacy", "p4"):
                return self.sendj({"error": "execution_engine 仅支持 legacy 或 p4"}, 400)
            p4_requested = execution_engine == "p4"
            if p4_requested and target_seconds is None:
                return self.sendj({"error": "P4 canary 必须使用 target_seconds 指定单段时长"}, 400)
            if target_seconds is not None:
                if p4_requested and (isinstance(target_seconds, bool)
                        or (isinstance(target_seconds, float) and not target_seconds.is_integer())
                        or (isinstance(target_seconds, str) and not re.fullmatch(r"\d{1,2}", target_seconds.strip()))):
                    return self.sendj({"error": "P4 单段时长必须是 4–12 的整数秒"}, 400)
                try:
                    ts = int(target_seconds)
                except Exception:
                    return self.sendj({"error": "target_seconds 格式无效"}, 400)
                if p4_requested:
                    if cfg().get("video_p4_canary_enabled") is not True:
                        return self.sendj({"error": "P4 canary 功能开关尚未由管理员启用"}, 409)
                    if ts < 4 or ts > 12:
                        return self.sendj({"error": "P4 单段 canary 时长仅允许 4–12 秒"}, 400)
                    if model not in ("agnes-video-2.5-flash", "agnes-video-2.5"):
                        return self.sendj({"error": "P4 canary 仅支持 Agnes Video 2.5 / 2.5 Flash"}, 400)
                    if (d.get("storyboard") is not None or d.get("plan_id") or d.get("characters")
                            or d.get("spatial_plan") is not None or d.get("seed") is not None
                            or d.get("input_mode", "text") != "text"
                            or any(d.get(key) for key in ("image", "image_uri", "first_frame",
                                                          "first_frame_uri", "reference_images",
                                                          "character_reference_assets"))):
                        return self.sendj({"error": "当前 P4 canary 版本仅接受单段纯文本请求，不接受导演方案或图片输入"}, 400)
                    num_segments = 1
                    segment_seconds = ts
                else:
                    if ts not in LONG_VIDEO_SECONDS:
                        return self.sendj({"error": "target_seconds 仅支持 30 或 60"}, 400)
                    if model == "agnes-video-v2.0":
                        return self.sendj({"error": "v2.0 模型不支持长视频分段"}, 400)
                    num_segments = ts // SEGMENT_SECONDS
                    segment_seconds = SEGMENT_SECONDS
                parent_id = "lv_%d" % int(time.time() * 1000)
                submitted_storyboard = d.get("storyboard")
                submitted_plan_id = str(d.get("plan_id") or "").strip()
                normalized_storyboard = None
                ai2_plan_claim = None
                if p4_requested:
                    segment_prompts = [prompt]
                elif submitted_plan_id:
                    try:
                        submitted_characters = d.get("characters") if isinstance(d.get("characters"), list) else []
                        cast_metadata = [{
                            "id": str(row.get("id") or ("CHAR_%03d" % (index + 1))),
                            "name": str(row.get("name") or "").strip(),
                            "appearance": str(row.get("appearance") or "").strip(),
                            "wardrobe": str(row.get("wardrobe") or "").strip(),
                        } for index, row in enumerate(submitted_characters) if isinstance(row, dict)]
                        ai2_plan_claim = ai_director_plan_store.claim_plan(
                            DATA, submitted_plan_id, get_bearer_token(self.headers), ts, model,
                            characters=cast_metadata)
                        if ai2_plan_claim.get("prompt") != prompt:
                            ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                            return self.sendj({"error": "创意文本已变化，请重新运行 AI 导演策划"}, 409)
                        normalized_storyboard, segment_prompts = _prepare_ai2_plan_for_submission(
                            ai2_plan_claim["plan"], ts, ai2_plan_claim.get("prompt", ""))
                    except ai_director_plan_store.PlanStoreError as exc:
                        return self.sendj({"error": "AI 导演方案凭据无效或已过期：" + str(exc)}, 409)
                    except (TypeError, ValueError, storyboard_director.StoryboardPlanError) as exc:
                        if ai2_plan_claim:
                            ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                        return self.sendj({"error": "AI 导演方案结构复核失败：" + str(exc)[:260], "video_tasks_created": 0}, 422)
                    if submitted_storyboard is not None:
                        ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                        return self.sendj({"error": "只接受 plan_id，不接受客户端改写的 storyboard"}, 400)
                elif submitted_storyboard is not None:
                    try:
                        raw_profiles = d.get("characters") if isinstance(d.get("characters"), list) else []
                        profile_metadata = [{k: row.get(k, "") for k in ("id", "name", "appearance", "wardrobe")}
                                            for row in raw_profiles if isinstance(row, dict)]
                        normalized_storyboard = storyboard_director.validate_plan(
                            submitted_storyboard, ts, profile_metadata, prompt)
                        repair_meta = submitted_storyboard.get("auto_repair") if isinstance(submitted_storyboard, dict) else None
                        if isinstance(repair_meta, dict):
                            try:
                                repair_attempts = max(0, min(5, int(repair_meta.get("attempts", 0))))
                            except (TypeError, ValueError):
                                repair_attempts = 0
                            repair_status = str(repair_meta.get("status") or "unknown")[:32]
                            if repair_status not in ("not_needed", "repaired", "still_blocked", "repair_error", "blocked_limit_zero", "unknown"):
                                repair_status = "unknown"
                            normalized_storyboard["auto_repair"] = {
                                "enabled": True, "attempts": repair_attempts,
                                "max_attempts": 5, "status": repair_status,
                                "video_tasks_created": 0, "video_quota_used": 0,
                            }
                        preflight = normalized_storyboard.get("preflight") or {}
                        if preflight.get("status") == "blocked":
                            return self.sendj({"error": "导演方案未通过本地预检；未创建视频任务", "preflight": preflight, "video_tasks_created": 0}, 422)
                        segment_prompts = storyboard_director.build_segment_prompts(normalized_storyboard)
                    except storyboard_director.StoryboardPlanError as exc:
                        return self.sendj({"error": "导演方案无效：" + str(exc), "video_tasks_created": 0}, 422)
                else:
                    segment_prompts = build_segment_prompts(prompt, num_segments)
                # Validate an optional fixed spatial/camera plan before writing assets or creating tasks.
                normalized_spatial_plan = None
                if d.get("spatial_plan") is not None:
                    if p4_requested:
                        return self.sendj({"error": "P4 canary 不接受 spatial_plan", "video_tasks_created": 0}, 400)
                    try:
                        normalized_spatial_plan = video_spatial_plan.validate_spatial_plan(
                            d.get("spatial_plan"), num_segments)
                        segment_prompts = [video_spatial_plan.append_segment_prompt(
                            value, normalized_spatial_plan, index)
                            for index, value in enumerate(segment_prompts)]
                    except (TypeError, ValueError) as exc:
                        return self.sendj({"error": "空间/摄影机方案无效：" + str(exc),
                                           "video_tasks_created": 0}, 422)
                try:
                    base_seed = video_spatial_plan.stable_seed(prompt, parent_id, d.get("seed"))
                except ValueError as exc:
                    return self.sendj({"error": str(exc), "video_tasks_created": 0}, 400)

                # Validate the submitted director plan before writing reference
                # images, so a rejected plan cannot leave orphaned assets.
                try:
                    characters, character_reference_assets = character_consistency.persist(
                        DATA, parent_id, d.get("characters"), model)
                except ValueError as exc:
                    if ai2_plan_claim:
                        ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                    return self.sendj({"error": str(exc)}, 400)
                except Exception:
                    if ai2_plan_claim:
                        ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                    return self.sendj({"error": "角色参考图保存失败，请重试"}, 500)
                if normalized_storyboard:
                    known_character_ids = {str(x.get("id")) for x in characters if isinstance(x, dict)}
                    for director_character in normalized_storyboard.get("characters", []):
                        cid = str(director_character.get("id") or "")
                        if cid and cid not in known_character_ids:
                            characters.append({
                                "id": cid,
                                "name": director_character.get("name", ""),
                                "appearance": director_character.get("appearance", ""),
                                "wardrobe": director_character.get("wardrobe", ""),
                                "reference_numbers": [],
                            })
                            known_character_ids.add(cid)
                segments = []
                segment_jobs = []
                for idx in range(num_segments):
                    seg_prompt = segment_prompts[idx]
                    seg_body = {
                        "model": model,
                        "prompt": seg_prompt,
                        "seconds": str(segment_seconds),
                        "size": "720P" if model == "agnes-video-2.5-flash" else "1080P",
                        "mode": "text",
                    }
                    seg_job = _job_record("pending", model, prompt, None, None, None,
                                          {"target_seconds": ts, "segment_index": idx,
                                           "segment_seconds": segment_seconds, "parent_id": parent_id})
                    segment_jobs.append((seg_body, seg_job))
                    segment_record = {"index": idx, "video_id": None, "status": "pending_creation",
                                      "progress": 0, "url": None, "error": None,
                                      "generation_prompt": seg_prompt,
                                      "seed": video_spatial_plan.segment_seed(base_seed, idx)}
                    if normalized_spatial_plan:
                        segment_record["start_keyframe_id"] = normalized_spatial_plan["anchors"][idx]["id"]
                        segment_record["end_keyframe_id"] = normalized_spatial_plan["anchors"][idx + 1]["id"]
                    segments.append(segment_record)
                # The parent is persisted BEFORE any upstream request. A single
                # global worker submits one segment at a time and resumes this
                # queue after process restart.
                for segment in segments:
                    segment.update({
                        "status": "pending_creation",
                        "next_create_at": int(time.time()),
                        "create_attempts": 0,
                        "auto_create_attempts": 0,
                        "rate_limit_attempts": 0,
                    })
                # Build parent job record
                parent_rec = {
                    "id": parent_id,
                    "long": True,
                    "model": model,
                    "prompt": prompt,
                    "total_seconds": ts,
                    "segment_seconds": segment_seconds,
                    "num_segments": num_segments,
                    "segments": segments,
                    "seed": base_seed,
                    "aspect_ratio": "16:9",
                    "spatial_plan": normalized_spatial_plan,
                    "keyframe_sequence": (normalized_spatial_plan or {}).get("keyframe_urls", []),
                    "characters": characters,
                    "character_reference_assets": character_reference_assets,
                    "storyboard": normalized_storyboard,
                    "director_quality_enabled": bool(normalized_storyboard),
                    "director_quality_mode": 2 if normalized_storyboard else 0,
                    "director_plan_fingerprint": (normalized_storyboard or {}).get("fingerprint"),
                    "director_plan_id": submitted_plan_id or None,
                    "director_pipeline_version": 2 if submitted_plan_id else (1 if normalized_storyboard else 0),
                    "continuity": {"enabled": bool(normalized_storyboard or normalized_spatial_plan),
                                   "strategy": ("sequential_dual_keyframe"
                                                if (normalized_spatial_plan or {}).get("keyframe_urls")
                                                else ("sequential_keyframe" if (normalized_storyboard or normalized_spatial_plan)
                                                      else "prompt_only"))},
                    "boundary_qa_enabled": bool(normalized_spatial_plan),
                    "status": "queued",
                    "progress": 0,
                    "input_type": "reference" if character_reference_assets else "text",
                    "merge_status": "pending",
                    "merged_url": None,
                    "created_at": int(time.time()),
                }
                if p4_requested:
                    try:
                        outbox_entry = make_outbox_entry(parent_id, model, segment_prompts[0], ts, 0)
                    except Exception:
                        return self.sendj({"error": "P4 请求契约校验失败；未创建任务"}, 422)
                    parent_rec["execution_v2"] = {
                        "schema_version": 1, "engine": "p4", "canary": True,
                        "provider_submission_approved": False, "approved_at": None,
                        "outbox": {"schema_version": 1, "entries": [outbox_entry]},
                    }
                    parent_rec["merge_status"] = "p4_stage_d_pending"
                if p4_requested:
                    # Parent + one-entry outbox are one locked atomic jobs.json write.
                    with _jobs_lock:
                        jobs = jobs_load()
                        if parent_id in jobs:
                            return self.sendj({"error": "任务 ID 冲突，请重试"}, 409)
                        open_p4 = [jid for jid, row in jobs.items()
                                   if isinstance(row, dict)
                                   and (row.get("execution_v2") or {}).get("engine") == "p4"
                                   and (row.get("execution_v2") or {}).get("canary_closed") is not True]
                        if open_p4:
                            return self.sendj({"error": "已有未关闭的 P4 单项目 canary；请先完成其核对，不允许并行测试"}, 409)
                        jobs[parent_id] = parent_rec
                        jobs_save(jobs)
                else:
                    # Preserve the legacy path's existing locked save contract.
                    jobs = jobs_load()
                    jobs[parent_id] = parent_rec
                    jobs_save_locked(jobs)
                if ai2_plan_claim and not ai_director_plan_store.consume_plan(
                        DATA, submitted_plan_id, ai2_plan_claim["reservation_id"], parent_id):
                    with _jobs_lock:
                        latest = jobs_load()
                        latest.pop(parent_id, None)
                        jobs_save_locked(latest)
                    ai_director_plan_store.release_plan(DATA, submitted_plan_id, ai2_plan_claim["reservation_id"])
                    return self.sendj({"error": "AI 导演方案确认状态发生变化；未提交视频任务，请重新策划"}, 409)
                _video_scheduler_wake.set()
                if p4_requested:
                    _p4_execution_wake.set()
                return self.sendj(parent_rec, 201)

            # ---- Short-video branch (existing behavior) ----
            model_params = {}
            if model == "cogvideox-flash":
                try:
                    cog_size = cogvideox_backend.normalize_cogvideox_size(d.get("size") or "1280x720")
                    cog_fps = cogvideox_backend.normalize_cogvideox_fps(d.get("fps", 30))
                    cog_duration = cogvideox_backend.normalize_cogvideox_duration(d.get("seconds", 5))
                    cog_quality = cogvideox_backend.normalize_cogvideox_quality(d.get("quality", "speed"))
                except (TypeError, ValueError) as exc:
                    return self.sendj({"error": str(exc)}, 400)
                with_audio = d.get("with_audio", True)
                if not isinstance(with_audio, bool):
                    return self.sendj({"error": "with_audio 必须是布尔值"}, 400)
                model_params = {"backend": "cogvideox-flash", "size": cog_size, "fps": cog_fps,
                                "seconds": str(cog_duration), "quality": cog_quality, "with_audio": with_audio}
                body = {"model": model, "prompt": prompt, **model_params}
            elif model == "agnes-video-v2.0":
                body = {
                    "model": model,
                    "prompt": prompt,
                    "width": int(d.get("width", 1152)),
                    "height": int(d.get("height", 768)),
                    "num_frames": int(d.get("num_frames", 81)),
                    "frame_rate": int(d.get("frame_rate", 24)),
                }
                model_params = {"width": body["width"], "height": body["height"], "num_frames": body["num_frames"], "frame_rate": body["frame_rate"]}
            else:
                seconds = str(d.get("seconds") or "5")
                try:
                    sec = float(seconds)
                except Exception:
                    return self.sendj({"error": "seconds 必须是 4 到 12 的数字字符串"}, 400)
                if not 4 <= sec <= 12:
                    return self.sendj({"error": "2.5/2.5-flash 的 seconds 必须限制在 4 到 12 秒"}, 400)
                body = {
                    "model": model,
                    "prompt": prompt,
                    "seconds": seconds,
                    "size": "720P" if model == "agnes-video-2.5-flash" else "1080P",
                    "mode": "text",
                }
                model_params = {"seconds": seconds, "size": body["size"]}

            image = d.get("image")
            if image:
                if backend == "cogvideox-flash":
                    if not str(image).startswith("https://"):
                        return self.sendj({"error": "CogVideoX-Flash 图生视频需要可公开访问的 HTTPS 图片链接；本地文件请先上传到 HTTPS 存储"}, 400)
                elif not (str(image).startswith("https://") or str(image).startswith("data:image/")):
                    return self.sendj({"error": "图片必须是 HTTPS 链接或图片 Data URI"}, 400)
                if len(str(image)) > 5_500_000:
                    return self.sendj({"error": "图片数据过大，请压缩后再试"}, 400)
                if model == "agnes-video-v2.0":
                    body["image"] = image
                elif backend != "cogvideox-flash":
                    body["mode"] = "keyframe"
                    body["first_frame"] = image
                    body["aspect_ratio"] = "16:9"

            if backend == "cogvideox-flash":
                zhipu_key = cogvideox_backend.get_zhipu_api_key(cfg())
                if not zhipu_key:
                    return self.sendj({"error": "请先配置 ZHIPU_API_KEY 或 config.json 中的 zhipu_api_key"}, 400)
                try:
                    sub = cogvideox_backend.submit_cogvideox_task(
                        prompt=prompt,
                        api_key=zhipu_key,
                        base_url=cogvideox_backend.get_zhipu_base_url(cfg()),
                        image_url=str(image) if image else None,
                        with_audio=model_params["with_audio"],
                        quality=model_params["quality"],
                        size=model_params["size"],
                        fps=model_params["fps"],
                        duration=int(model_params["seconds"]),
                    )
                    vid = sub["task_id"]
                    jid = vid
                    j = _job_record(jid, "cogvideox-flash", prompt, image, vid, None, {"backend": "cogvideox-flash", **model_params})
                    j["backend"] = "cogvideox-flash"
                    with _jobs_lock:
                        jobs = jobs_load()
                        jobs[jid] = j
                        jobs_save(jobs)
                    return self.sendj(j, 201)
                except Exception as exc:
                    return self.sendj({"error": f"CogVideoX 创建任务失败: {exc}"}, 502)

            try:
                _, r = call("POST", "https://apihub.agnes-ai.cn/v1/videos", token, body)
                vid = r.get("video_id")
                if not vid:
                    return self.sendj({"error": "创建接口未返回 video_id，未能确认任务已创建"}, 502)
                jid = vid
                j = _job_record(jid, model, prompt, image, vid, None, model_params)
                with _jobs_lock:
                    jobs = jobs_load()
                    jobs[jid] = j
                    jobs_save(jobs)
                return self.sendj(j, 201)
            except Exception:
                return self.sendj({"error": "创建任务失败，请稍后重试"}, 502)

        return self.sendj({"error": "not found"}, 404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8090"))
    start_ai_director_task_worker()
    start_video_create_scheduler()
    start_video_status_poller()
    start_video_execution_v2_worker()
    start_character_consistency_worker()
    if _director_quality_worker_startup_enabled():
        start_director_quality_worker()
    else:
        print("Director visual QA worker paused by AGNES_PAUSE_DIRECTOR_QUALITY_WORKER")
    start_auto_merge_worker()
    print("Termux AI Video Studio (Agens): http://127.0.0.1:%d" % port)
    http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
