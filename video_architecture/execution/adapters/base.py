"""Shared provider adapter request specification."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class RequestSpec:
    method: str
    url: str
    payload: dict[str, Any] | None = None
    operation: str = "create"
