"""Provider-neutral generation request contracts."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any
import hashlib, json, re

_ID = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]{0,127}$")

class ExecutionError(ValueError):
    """Invalid generation request or unsupported execution contract."""

@dataclass(frozen=True)
class GenerationRequest:
    request_id: str
    project_id: str
    segment_id: str
    model_id: str
    prompt: str
    input_mode: str = "text"
    workflow_kind: str = "short_video"
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    frame_count: int | None = None
    frame_rate: int | None = None
    output_size: str | None = None
    aspect_ratio: str | None = None
    image_uri: str | None = None
    first_frame_uri: str | None = None
    reference_image_uris: tuple[str, ...] = ()
    metadata: dict[str, Any] | None = None

    def validate(self) -> "GenerationRequest":
        for key in ("request_id", "project_id", "segment_id", "model_id"):
            value = getattr(self, key)
            if not isinstance(value, str) or not _ID.fullmatch(value):
                raise ExecutionError("invalid_" + key)
        if not isinstance(self.prompt, str) or not self.prompt.strip() or len(self.prompt) > 12000:
            raise ExecutionError("invalid_prompt")
        if self.input_mode not in ("text", "image", "keyframe", "reference"):
            raise ExecutionError("invalid_input_mode")
        if self.workflow_kind not in ("short_video", "long_video_segment"):
            raise ExecutionError("invalid_workflow_kind")
        if self.duration_seconds is not None:
            if isinstance(self.duration_seconds, bool) or not isinstance(self.duration_seconds, (int, float)) or self.duration_seconds <= 0:
                raise ExecutionError("invalid_duration_seconds")
        for key in ("width", "height", "frame_count", "frame_rate"):
            value = getattr(self, key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
                raise ExecutionError("invalid_" + key)
        if self.image_uri is not None:
            valid_image_uri=(isinstance(self.image_uri,str) and len(self.image_uri)<=5_500_000 and
                (self.image_uri.startswith("https://") or re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+",self.image_uri) is not None))
            if not valid_image_uri: raise ExecutionError("invalid_image_uri")
        if self.first_frame_uri is not None and (not isinstance(self.first_frame_uri,str) or not self.first_frame_uri.startswith("https://") or len(self.first_frame_uri)>4096):
            raise ExecutionError("invalid_first_frame_uri")
        refs = self.reference_image_uris
        if not isinstance(refs, (tuple, list)):
            raise ExecutionError("invalid_reference_image_uris")
        if any(not isinstance(x,str) or len(x)>3_000_000 or not (x.startswith("https://") or re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+",x) is not None) for x in refs):
            raise ExecutionError("invalid_reference_image_uri")
        if len(refs) != len(set(refs)):
            raise ExecutionError("duplicate_reference_image_uri")
        if self.input_mode == "image" and not self.image_uri:
            raise ExecutionError("image_mode_requires_image_uri")
        if self.input_mode != "image" and self.image_uri:
            raise ExecutionError("image_uri_requires_image_mode")
        if self.input_mode == "keyframe" and not self.first_frame_uri:
            raise ExecutionError("keyframe_mode_requires_first_frame_uri")
        if self.input_mode != "keyframe" and self.first_frame_uri:
            raise ExecutionError("first_frame_uri_requires_keyframe_mode")
        if self.input_mode == "reference" and not refs:
            raise ExecutionError("reference_mode_requires_images")
        if self.input_mode != "reference" and refs:
            raise ExecutionError("reference_images_require_reference_mode")
        if self.metadata is not None and not isinstance(self.metadata, dict):
            raise ExecutionError("invalid_metadata")
        return self

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        value = asdict(self)
        value["reference_image_uris"] = list(self.reference_image_uris)
        return value

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "GenerationRequest":
        if not isinstance(value, dict):
            raise ExecutionError("generation_request_must_be_object")
        try:
            obj = cls(**value)
        except TypeError as exc:
            raise ExecutionError("invalid_generation_request_fields") from exc
        return obj.validate()

    def fingerprint(self) -> str:
        payload = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def idempotency_key(self) -> str:
        # request_id is a caller-controlled generation revision. Reusing the same
        # project/segment/model/request_id with changed content is a conflict.
        # Provider-side idempotency is a separate capability and is not assumed.
        identity = "|".join((self.project_id, self.segment_id, self.model_id, self.request_id))
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()
