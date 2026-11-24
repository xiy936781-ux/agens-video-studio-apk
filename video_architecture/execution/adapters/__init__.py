from .base import RequestSpec
"""Video generation provider adapters."""
from .agnes import AdapterError, AdapterRegistry, AgnesVideoAdapter, SubmissionOutcomeUnknown
__all__ = ["AdapterError", "AdapterRegistry", "AgnesVideoAdapter", "RequestSpec", "SubmissionOutcomeUnknown"]
