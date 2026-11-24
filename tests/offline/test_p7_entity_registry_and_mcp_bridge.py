import json
import tempfile
import unittest
from pathlib import Path

import ai_director_task_store
import mcp_ai_director_bridge
from video_architecture.p7.ir import canonicalize_entity_registry as active_canonicalize
from video_architecture.p7_root_cause_candidate_20261121.ir import (
    canonicalize_entity_registry as candidate_canonicalize,
)


class EntityRegistryCanonicalizationTests(unittest.TestCase):
    def test_complementary_metadata_is_merged_for_same_entity(self):
        rows = [
            {"id": "CHAR_001", "name": "木工师傅", "category": "character"},
            {"id": "CHAR_001", "name": "木工师傅", "role": "primary_character"},
            {"id": "PROP_001", "name": "收纳箱", "category": "prop"},
            {"id": "PROP_001", "name": "收纳箱", "role": "primary_prop"},
        ]
        expected = [
            {"id": "CHAR_001", "name": "木工师傅", "category": "character", "role": "primary_character"},
            {"id": "PROP_001", "name": "收纳箱", "category": "prop", "role": "primary_prop"},
        ]
        for canonicalize in (active_canonicalize, candidate_canonicalize):
            with self.subTest(canonicalizer=canonicalize.__module__):
                self.assertEqual(canonicalize(rows), expected)

    def test_exact_duplicate_is_collapsed(self):
        rows = [{"id": "PROP_001", "name": "箱子"}, {"id": "PROP_001", "name": "箱子"}]
        self.assertEqual(active_canonicalize(rows), rows[:1])

    def test_conflicting_shared_field_remains_visible_for_fail_closed_validation(self):
        rows = [
            {"id": "CHAR_001", "name": "木工师傅", "category": "character"},
            {"id": "CHAR_001", "name": "另一人物", "role": "primary_character"},
        ]
        self.assertEqual(active_canonicalize(rows), rows)


class MCPContractVersionTests(unittest.TestCase):
    def test_bridge_defaults_new_tasks_to_v2(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(mcp_ai_director_bridge._new_contract_version(Path(directory)), 2)

    def test_explicit_false_switches_new_tasks_back_to_v1(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "config.json").write_text(
                json.dumps({"ai_director_p7_v2_shadow_enabled": False}), encoding="utf-8"
            )
            self.assertEqual(mcp_ai_director_bridge._new_contract_version(Path(directory)), 1)

    def test_true_or_non_boolean_false_like_value_keeps_v2_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "config.json")
            for value in (True, "false", 0, None):
                path.write_text(json.dumps({"ai_director_p7_v2_shadow_enabled": value}), encoding="utf-8")
                self.assertEqual(mcp_ai_director_bridge._new_contract_version(Path(directory)), 2)

    def test_task_summary_exposes_pinned_version(self):
        summary = mcp_ai_director_bridge.summarize_task({
            "task_id": "a" * 32, "state": "queued", "director_ir_contract_version": 2
        })
        self.assertEqual(summary["director_ir_contract_version"], 2)

    def test_create_task_response_exposes_version(self):
        with tempfile.TemporaryDirectory() as directory:
            result = ai_director_task_store.create_task(
                directory, "owner", "brief", 30, "agnes-video-2.5-flash",
                now=100, director_ir_contract_version=2,
            )
            self.assertEqual(result["director_ir_contract_version"], 2)


if __name__ == "__main__":
    unittest.main()
