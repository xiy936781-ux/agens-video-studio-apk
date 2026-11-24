from __future__ import annotations
import copy, hashlib, json, math, re, threading, unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

class AIDirectorError(RuntimeError):
 """A model, schema, or workflow error. Raw provider content is not exposed."""

class RepairCoverageError(AIDirectorError):
 """A repair patch changed something, but did not change the reviewed field(s)."""
 def __init__(self,message: str,feedback: dict):
  super().__init__(message)
  self.feedback=copy.deepcopy(feedback)
