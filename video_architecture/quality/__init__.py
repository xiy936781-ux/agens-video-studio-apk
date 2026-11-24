"""Provider-neutral evidence QA and delivery gates (shadow implementation)."""
from .contracts import (
    PROTOCOL_VERSION, QualityProtocolError, adapt_legacy_quality_result,
    verify_quality_record,
)
from .gates import evaluate_segment_submission_gate, evaluate_merge_gate, evaluate_delivery_gate

__all__ = [
    "PROTOCOL_VERSION", "QualityProtocolError", "adapt_legacy_quality_result",
    "verify_quality_record", "evaluate_segment_submission_gate",
    "evaluate_merge_gate", "evaluate_delivery_gate",
]
