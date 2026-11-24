"""Build provider-neutral segment requests from canonical project data."""
from __future__ import annotations
import copy, hashlib, json, re
from typing import Any
from ..registry import get_model_capability, RegistryError
from .contracts import GenerationRequest, ExecutionError


def _stable_request_id(project_id: str, segment_id: str, model_id: str,
                       project_fingerprint: str) -> str:
    source="|".join((project_id,segment_id,model_id,project_fingerprint))
    return "req_"+hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def build_generation_requests(project: dict, model_id: str, workflow_kind: str="short_video",
                              shot_options: dict[str, dict[str, Any]] | None=None,
                              frame_profile: dict | None=None) -> list[GenerationRequest]:
    """Create one request per canonical shot; do not guess missing prompts or inputs.

    The project must already be divided into model-compatible execution segments.
    If a shot duration exceeds model capability, fail closed rather than silently
    cutting a narrative beat or changing timing.
    """
    if not isinstance(project,dict): raise ExecutionError("project_must_be_object")
    project_id=project.get("project_id")
    if not isinstance(project_id,str) or not project_id: raise ExecutionError("project_id_required")
    try: capability=get_model_capability(model_id)
    except RegistryError as exc: raise ExecutionError(str(exc)) from None
    if capability.get("kind")!="video_generation": raise ExecutionError("model_is_not_video_generation")
    observations=capability.get("workbench_observations",{})
    if workflow_kind=="long_video_segment": profile=observations.get("long_video",{})
    elif workflow_kind=="short_video": profile=observations.get("short_video",{})
    else: raise ExecutionError("invalid_workflow_kind")
    if profile.get("available") is not True: raise ExecutionError("workflow_not_supported_by_model")
    options=shot_options or {}
    if not isinstance(options,dict): raise ExecutionError("invalid_shot_options")
    frame_profile=frame_profile or {}
    if not isinstance(frame_profile,dict): raise ExecutionError("invalid_frame_profile")
    if set(frame_profile)-{"num_frames","frame_rate","width","height"}:
        raise ExecutionError("unknown_frame_profile_field")
    if model_id!="agnes-video-v2.0" and frame_profile:
        raise ExecutionError("frame_profile_not_supported_by_model")
    project_fingerprint=hashlib.sha256(json.dumps(project,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()
    requests=[]; seen=set()
    for sequence in project.get("sequences") or []:
        if not isinstance(sequence,dict): continue
        for scene in sequence.get("scenes") or []:
            if not isinstance(scene,dict): continue
            for shot in scene.get("shots") or []:
                if not isinstance(shot,dict): continue
                segment_id=shot.get("id")
                if not isinstance(segment_id,str) or not segment_id or segment_id in seen:
                    raise ExecutionError("missing_or_duplicate_stable_shot_id")
                seen.add(segment_id)
                prompt=shot.get("visual_prompt")
                if not isinstance(prompt,str) or not prompt.strip():
                    raise ExecutionError("shot_visual_prompt_required:"+segment_id)
                option=options.get(segment_id,{})
                if not isinstance(option,dict): raise ExecutionError("invalid_shot_execution_option")
                allowed_options={"input_mode","image_uri","first_frame_uri","reference_image_uris",
                                 "output_size","aspect_ratio","width","height","frame_count","frame_rate"}
                if set(option)-allowed_options: raise ExecutionError("unknown_shot_execution_option_field:"+segment_id)
                duration=shot.get("duration_seconds")
                if workflow_kind=="long_video_segment":
                    if isinstance(duration,bool) or not isinstance(duration,(int,float)) or duration<=0:
                        raise ExecutionError("shot_duration_required:"+segment_id)
                    bounds=profile.get("segment_seconds_range") or {}
                    if duration<bounds.get("minimum",0) or duration>bounds.get("maximum",0):
                        raise ExecutionError("shot_duration_outside_model_capability:"+segment_id)
                input_mode=option.get("input_mode","text")
                request_kwargs={
                    "request_id":_stable_request_id(project_id,segment_id,model_id,project_fingerprint),
                    "project_id":project_id,"segment_id":segment_id,"model_id":model_id,
                    "prompt":prompt.strip(),"input_mode":input_mode,"workflow_kind":workflow_kind,
                    "metadata":{"sequence_id":sequence.get("id"),"scene_id":scene.get("id"),
                                "shot_order":shot.get("order"),"entity_refs":copy.deepcopy(shot.get("entity_refs") or []),
                                "asset_refs":copy.deepcopy(shot.get("asset_refs") or [])}}
                if model_id=="agnes-video-v2.0":
                    spec=frame_profile or observations.get("short_video",{}).get("defaults",{})
                    request_kwargs.update({"frame_count":option.get("frame_count",spec.get("num_frames",81)),
                                           "frame_rate":option.get("frame_rate",spec.get("frame_rate",24)),
                                           "width":option.get("width",spec.get("width",1152)),
                                           "height":option.get("height",spec.get("height",768))})
                    if input_mode=="image": request_kwargs["image_uri"]=option.get("image_uri")
                else:
                    request_kwargs["duration_seconds"]=duration
                    for key in ("output_size","aspect_ratio","first_frame_uri","image_uri","reference_image_uris"):
                        if key in option: request_kwargs[key]=tuple(option[key]) if key=="reference_image_uris" else option[key]
                request=GenerationRequest(**request_kwargs).validate()
                requests.append(request)
    if not requests: raise ExecutionError("project_has_no_shots")
    return requests
