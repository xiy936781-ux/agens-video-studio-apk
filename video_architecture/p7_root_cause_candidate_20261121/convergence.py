"""Bounded, no-progress-aware repair controller.

The controller never calls a provider itself. A caller may inject an approved
repair callback; otherwise unresolved issues are explicitly handed to review.
"""
from __future__ import annotations
import copy
import hashlib
import json
from typing import Callable, Any

class ConvergenceController:
    def __init__(self, max_rounds: int = 2):
        if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or not 0 <= max_rounds <= 3:
            raise ValueError("max_rounds_must_be_between_0_and_3")
        self.max_rounds = max_rounds

    @staticmethod
    def issue_fingerprint(issues: list[dict]) -> str:
        rows = [{k: issue.get(k) for k in ("rule_id", "field_path", "severity", "message", "shot_id", "beat_id")} for issue in issues]
        rows.sort(key=lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True, default=str))
        raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def run(self, candidate: dict, validate: Callable[[dict], list[dict]],
            repair: Callable[[dict, list[dict], int], dict] | None = None) -> dict:
        working = copy.deepcopy(candidate)
        rounds = []
        seen = set()
        issues = validate(working)
        for round_number in range(self.max_rounds + 1):
            fingerprint = self.issue_fingerprint(issues)
            if not issues:
                return {"status": "converged", "candidate": working, "issues": [], "rounds": rounds,
                        "repair_calls": len(rounds), "stop_reason": "all_invariants_pass"}
            if fingerprint in seen:
                return {"status": "needs_review", "candidate": working, "issues": issues, "rounds": rounds,
                        "repair_calls": len(rounds), "stop_reason": "duplicate_issue_fingerprint"}
            seen.add(fingerprint)
            if repair is None:
                return {"status": "needs_review", "candidate": working, "issues": issues, "rounds": rounds,
                        "repair_calls": len(rounds), "stop_reason": "no_repair_callback"}
            if round_number >= self.max_rounds:
                break
            next_candidate = repair(copy.deepcopy(working), copy.deepcopy(issues), round_number + 1)
            if not isinstance(next_candidate, dict):
                return {"status": "needs_review", "candidate": working, "issues": issues, "rounds": rounds,
                        "repair_calls": len(rounds), "stop_reason": "invalid_repair_result"}
            next_issues = validate(next_candidate)
            next_fingerprint = self.issue_fingerprint(next_issues)
            progress = len(next_issues) < len(issues) or next_fingerprint != fingerprint
            rounds.append({"round": round_number + 1, "issues_before": len(issues),
                           "issues_after": len(next_issues), "progress": progress,
                           "before_fingerprint": fingerprint, "after_fingerprint": next_fingerprint})
            if not progress:
                return {"status": "needs_review", "candidate": working, "issues": issues, "rounds": rounds,
                        "repair_calls": len(rounds), "stop_reason": "no_progress"}
            working, issues = next_candidate, next_issues
        return {"status": "needs_review", "candidate": working, "issues": issues, "rounds": rounds,
                "repair_calls": len(rounds), "stop_reason": "max_repair_rounds_reached"}
