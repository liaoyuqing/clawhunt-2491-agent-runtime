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


    def test_run_summary_is_last_and_aggregates_tokens(self):
        from reference.models import StepRequest

        env = Env()
        report = env.run(
            StepRequest("data.read", {"id": "ACC-1"}, tokens_in=11, tokens_out=7),
            StepRequest("data.read", {"id": "ACC-2"}, tokens_in=5, tokens_out=3),
        )
        records = env.audit.records
        self.assertEqual(len(records), 3)
        self.assertEqual(report.audit_count, 3)
        self.assertEqual(report.status, "completed")
        self.assertIsNone(report.deny_code)
        self.assertEqual([row["step_index"] for row in records], [1, 2, 0])
        summary = records[-1]
        self.assertEqual(tuple(summary.keys()), AUDIT_FIELDS)
        self.assertEqual(summary["schema_version"], "1.0")
        self.assertEqual(summary["run_id"], report.run_id)
        self.assertEqual(summary["step_index"], 0)
        self.assertEqual(summary["agent_id"], "test-agent")
        self.assertEqual(summary["tool_name"], "run.summary")
        self.assertEqual(summary["actor_id"], "user-init-1")
        self.assertEqual(summary["org_id"], "org-test-001")
        self.assertEqual(summary["site_id"], "site-test-a")
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["tokens_in"], 16)
        self.assertEqual(summary["tokens_out"], 10)
        self.assertEqual(summary["model_alias"], "test-model")
        self.assertIsInstance(summary["duration_ms"], int)
        self.assertGreaterEqual(summary["duration_ms"], 0)
        self.assertLessEqual(summary["started_at"], summary["ended_at"])
        self.assertTrue(summary["output_summary"].startswith("运行结束：completed"))
        for field in (
            "side_effect", "dispatch_mode", "permission_point",
            "input_digest", "input_summary", "output_digest",
            "deny_code", "queue_id", "approver_id",
        ):
            self.assertIsNone(summary[field], field)

    def test_every_run_writes_exactly_one_run_summary(self):
        from reference.models import Principal

        env = Env()
        outsider = Principal(
            "user-out", "org-other", "site-test-a",
            frozenset({"data.read"}), frozenset({"site-test-a"}),
        )
        denied = env.run(read_step(id="ACC-1"), principal=outsider)
        rows = env.audit.by_run(denied.run_id)
        self.assertEqual(len(rows), 2)
        self.assertEqual(denied.audit_count, 2)
        summaries = [row for row in rows if row["tool_name"] == "run.summary"]
        self.assertEqual(len(summaries), 1)
        summary = summaries[0]
        self.assertEqual((rows[0]["step_index"], rows[1]["step_index"]), (1, 0))
        self.assertEqual(summary["status"], "denied")
        self.assertEqual(summary["deny_code"], "ORG_MISMATCH")
        self.assertEqual((summary["tokens_in"], summary["tokens_out"]), (0, 0))
        self.assertEqual(summary["output_summary"].split("，", 1)[0], "运行结束：denied")
        denied_run = env.run(read_step(id="ACC-2"))
        denied_rows = env.audit.by_run(denied_run.run_id)
        self.assertEqual(len(denied_rows), 2)
        self.assertEqual(len([row for row in denied_rows if row["tool_name"] == "run.summary"]), 1)
        self.assertEqual(denied_run.audit_count, 2)


if __name__ == "__main__":
    unittest.main()
