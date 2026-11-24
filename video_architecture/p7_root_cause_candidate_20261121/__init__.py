"""P7 unified director IR and deterministic compiler; safe to import offline."""
P7_VERSION = "7.1.0-rca1"

from .pipeline import run_p7, compile_plan
from .ir import adapt_legacy_plan
from .validate import validate_ir

__version__ = P7_VERSION
__all__ = ["P7_VERSION", "__version__", "run_p7", "compile_plan", "adapt_legacy_plan", "validate_ir"]
