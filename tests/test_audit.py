"""AC1 审计字段：字段齐全、顺序固定、摘要脱敏、逐行 JSON。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env, read_step  # noqa: E402
from reference.audit import (  # noqa: E402
    AUDIT_FIELDS,
    MAX_SUMMARY_CHARS,
    REQUIRED_FIELDS,
    AuditLog,
    build_record,
    digest,
    redact,
    summarise,
)


class AuditFieldTest(unittest.TestCase):
    def test_record_contains_every_field_in_order(self):
        env = Env()
        env.run(read_step(id="ACC-1"))
        record = env.audit.records[0]
        self.assertEqual(tuple(record.keys()), AUDIT_FIELDS)

    def test_required_fields_are_enforced(self):
        with self.assertRaises(ValueError):
            build_record(run_id="run-1")

    def test_schema_version_is_filled_automatically(self):
        env = Env()
        env.run(read_step(id="ACC-1"))
        self.assertEqual(env.audit.records[0]["schema_version"], "1.0")

    def test_digest_is_stable_and_compact(self):
        first = digest({"a": 1, "b": [2, 3]})
        second = digest({"b": [2, 3], "a": 1})
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))
        parts = first.split(":")
        self.assertEqual(len(parts[1]), 16)
        self.assertTrue(parts[2].isdigit())

    def test_secret_keys_are_redacted(self):
        safe = redact({"api_key": "value", "authorization": "value", "nested": {"password": "value"}})
        self.assertEqual(safe["api_key"], "[redacted]")
        self.assertEqual(safe["authorization"], "[redacted]")
        self.assertEqual(safe["nested"]["password"], "[redacted]")

    def test_token_like_value_is_redacted(self):
        token = "A1b2C3d4E5f6G7h8I9j0K1l2"
        self.assertEqual(redact({"field": token})["field"], "[redacted]")

    def test_summary_is_bounded(self):
        text = summarise({"note": "x" * 1000})
        self.assertLessEqual(len(text), MAX_SUMMARY_CHARS)
        self.assertTrue(text.endswith("(truncated)"))

    def test_short_value_stays_readable(self):
        self.assertEqual(summarise({"account_id": "ACC-1"}), '{"account_id": "ACC-1"}')

    def test_jsonl_file_matches_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            log = AuditLog(path)
            log.write(build_record(
                run_id="run-1",
                step_index=1,
                agent_id="agent-1",
                tool_name="data.read",
                actor_id="user-1",
                org_id="org-1",
                status="success",
                started_at="2026-01-01T00:00:00.000Z",
                ended_at="2026-01-01T00:00:00.010Z",
            ))
            lines = path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0]), log.records[0])

    def test_steps_carry_tokens_and_duration(self):
        env = Env()
        from reference.models import StepRequest

        env.run(StepRequest("data.read", {"id": "ACC-1"}, tokens_in=11, tokens_out=7))
        record = env.audit.records[0]
        self.assertEqual(record["tokens_in"], 11)
        self.assertEqual(record["tokens_out"], 7)
        self.assertIsInstance(record["duration_ms"], int)

    def test_required_fields_is_subset_of_fields(self):
        self.assertTrue(set(REQUIRED_FIELDS).issubset(set(AUDIT_FIELDS)))


if __name__ == "__main__":
    unittest.main()
