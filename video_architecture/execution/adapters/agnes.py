"""Agnes Video API adapter; translates canonical requests without networking."""
from __future__ import annotations
from typing import Any
from urllib.parse import quote, urlparse
import re
from ...registry import get_model_capability, RegistryError
from ..contracts import GenerationRequest, ExecutionError
from .base import RequestSpec

BASE_URL = "https://apihub.agnes-ai.com"
CREATE_PATH = "/v1/videos"
STATUS_PATH = "/agnesapi"

class AdapterError(ValueError): pass
class SubmissionOutcomeUnknown(AdapterError):
    """The provider may have accepted a request, but no video ID was confirmed."""

class AgnesVideoAdapter:
    provider_id = "agnes"

    def __init__(self, model_id: str, base_url: str = BASE_URL):
        try: capability = get_model_capability(model_id)
        except RegistryError as exc: raise AdapterError(str(exc)) from None
        if capability.get("provider") != "Agnes API" or capability.get("kind") != "video_generation":
            raise AdapterError("model_is_not_an_agnes_video_model")
        parsed=urlparse(str(base_url))
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
            raise AdapterError("invalid_provider_base_url")
        self.model_id = model_id
        self.capability = capability
        self.base_url = str(base_url).rstrip("/")
        self.provider_idempotency_supported = bool(
            capability.get("provider_features", {}).get("idempotency_key") is True)

    def build_create_spec(self, request: GenerationRequest) -> RequestSpec:
        request.validate()
        if request.model_id != self.model_id:
            raise AdapterError("request_model_does_not_match_adapter")
        observed = self.capability.get("workbench_observations", {})
        if self.model_id == "agnes-video-v2.0":
            if request.workflow_kind != "short_video":
                raise AdapterError("long_video_not_supported_by_model")
            if request.input_mode not in ("text", "image"):
                raise AdapterError("input_mode_not_supported_by_model")
            if request.duration_seconds is not None or request.output_size is not None or request.first_frame_uri or request.reference_image_uris:
                raise AdapterError("request_contains_fields_not_supported_by_model")
            if observed.get("short_video", {}).get("available") is not True:
                raise AdapterError("short_video_not_supported")
            payload = {
                "model": self.model_id,
                "prompt": request.prompt,
                "width": request.width or observed["short_video"]["defaults"]["width"],
                "height": request.height or observed["short_video"]["defaults"]["height"],
                "num_frames": request.frame_count or observed["short_video"]["defaults"]["num_frames"],
                "frame_rate": request.frame_rate or observed["short_video"]["defaults"]["frame_rate"],
            }
            if request.input_mode == "image": payload["image"] = request.image_uri
            return RequestSpec("POST", self.base_url + CREATE_PATH, payload)

        is_long = request.workflow_kind == "long_video_segment"
        profile = observed.get("long_video", {}) if is_long else observed.get("short_video", {})
        if profile.get("available") is not True:
            raise AdapterError("long_video_not_supported_by_model" if is_long else "short_video_not_supported")
        if request.image_uri or request.width is not None or request.height is not None or request.frame_count is not None or request.frame_rate is not None:
            raise AdapterError("request_contains_fields_not_supported_by_model")
        bounds = profile.get("segment_seconds_range") or observed.get("short_video", {}).get("segment_seconds_range") or {}
        seconds = request.duration_seconds
        if seconds is None or seconds < bounds.get("minimum", 0) or seconds > bounds.get("maximum", 0):
            raise AdapterError("duration_outside_model_observed_range")
        accepted_modes = set(profile.get("input_modes") if is_long else profile.get("modes") or [])
        if is_long and not accepted_modes:
            accepted_modes = {"text", "keyframe"}
        mode_map = {"text": "text", "keyframe": "keyframe", "reference": "reference"}
        if request.input_mode not in mode_map or mode_map[request.input_mode] not in accepted_modes:
            raise AdapterError("input_mode_not_supported_by_model")
        default_size = profile.get("output_size") if is_long else profile.get("output_size_default")
        default_size = default_size or observed.get("short_video", {}).get("output_size_default")
        output_size = request.output_size or default_size
        sizes = profile.get("output_sizes") or [default_size]
        if output_size not in sizes:
            raise AdapterError("output_size_not_supported_by_model")
        payload = {"model": self.model_id, "prompt": request.prompt,
                   "seconds": self._seconds_string(seconds), "size": output_size,
                   "mode": mode_map[request.input_mode]}
        if request.input_mode == "keyframe":
            payload["first_frame"] = request.first_frame_uri
            if not is_long:
                aspect_ratio = request.aspect_ratio or profile.get("keyframe_aspect_ratio_default", "16:9")
                supported_ratios = profile.get("supported_aspect_ratios") or [profile.get("keyframe_aspect_ratio_default", "16:9")]
                if aspect_ratio not in supported_ratios:
                    raise AdapterError("aspect_ratio_not_supported_by_model")
                payload["aspect_ratio"] = aspect_ratio
        elif request.input_mode == "reference":
            limit = int(profile.get("reference_image_limit", 0))
            if not limit or len(request.reference_image_uris) > limit:
                raise AdapterError("reference_image_count_outside_model_capability")
            payload["images"] = list(request.reference_image_uris)
        return RequestSpec("POST", self.base_url + CREATE_PATH, payload)

    def build_status_spec(self, video_id: str) -> RequestSpec:
        if not isinstance(video_id, str) or not video_id.strip() or not re.fullmatch(r"[A-Za-z0-9._ -]{1,256}", video_id):
            raise AdapterError("invalid_video_id")
        url = self.base_url + STATUS_PATH + "?video_id=" + quote(video_id, safe="") + "&model_name=" + quote(self.model_id, safe="")
        return RequestSpec("GET", url, None, "status")

    @staticmethod
    def _seconds_string(value: float) -> str:
        return str(int(value)) if float(value).is_integer() else format(float(value), ".6g")

    @staticmethod
    def parse_create_response(status_code: int, payload: Any) -> str:
        if not isinstance(status_code, int) or status_code < 200 or status_code >= 300:
            raise AdapterError("provider_create_rejected")
        video_id = payload.get("video_id") if isinstance(payload, dict) else None
        if not isinstance(video_id, str) or not video_id.strip() or not re.fullmatch(r"[A-Za-z0-9._ -]{1,256}", video_id):
            raise SubmissionOutcomeUnknown("provider_response_missing_or_invalid_video_id")
        return video_id

    @staticmethod
    def sanitize_status(payload: Any) -> dict:
        if not isinstance(payload, dict):
            raise AdapterError("invalid_status_payload")
        safe={}
        if isinstance(payload.get("status"),str): safe["status"]=payload["status"][:40]
        progress=payload.get("progress")
        if isinstance(progress,(int,float)) and not isinstance(progress,bool): safe["progress"]=max(0,min(100,progress))
        url=payload.get("url")
        if isinstance(url,str) and url.startswith("https://") and len(url)<=4096: safe["url"]=url
        # Do not persist provider free text; it may echo prompts, signed URLs,
        # or credentials. The queue only needs bounded status/error identifiers.
        code=payload.get("error_code")
        if isinstance(code, int) and not isinstance(code, bool): safe["error_code"] = str(code)
        return safe

class AdapterRegistry:
    def __init__(self): self._adapters = {}
    def register(self, model_id: str, adapter_factory):
        if not isinstance(model_id, str) or not model_id or model_id in self._adapters:
            raise AdapterError("duplicate_or_invalid_adapter_registration")
        if not callable(adapter_factory): raise AdapterError("adapter_factory_must_be_callable")
        self._adapters[model_id] = adapter_factory
    def for_model(self, model_id: str):
        try: factory = self._adapters[model_id]
        except KeyError: raise AdapterError("no_adapter_registered_for_model") from None
        return factory(model_id)
    @classmethod
    def from_capabilities(cls, adapter_factories: dict[str, Any]):
        """Bind model IDs to adapters by the capability registry's adapter_id."""
        from ...registry import model_capabilities
        registry = cls()
        for model_id, capability in model_capabilities().items():
            adapter_id = capability.get("adapter_id")
            if adapter_id in adapter_factories:
                registry.register(model_id, adapter_factories[adapter_id])
        return registry

    @classmethod
    def with_agnes_models(cls):
        return cls.from_capabilities({"agnes_video_v1": AgnesVideoAdapter})
