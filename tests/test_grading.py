"""AC2：三级执行路径、注册期拒绝、越界终止。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env, draft_step, read_step, send_step  # noqa: E402
from reference.models import DispatchMode, SideEffect, ToolSpec  # noqa: E402
from reference.registry import DirectExecutionForbidden, RegistrationError  # noqa: E402


class SequenceClock:
    def __init__(self, values):
        self.values = list(values)
        self.index = 0

    def __call__(self):
        value = self.values[min(self.index, len(self.values) - 1)]
        self.index += 1
        return value


class GradingTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def test_read_only_executes_automatically(self):
        report = self.env.run(read_step(id="ACC-1"))
        self.assertEqual(report.status, "completed")
        self.assertEqual(report.steps[0]["status"], "success")
        self.assertEqual(self.env.calls["read"], 1)
        self.assertEqual(len(self.env.queue.pending()), 0)
        self.assertEqual(self.env.audit.records[0]["status"], "success")
        self.assertEqual(self.env.audit.records[0]["side_effect"], "read_only")

    def test_draft_write_only_writes_draft_then_queues(self):
        report = self.env.run(draft_step(amount=1200))
        self.assertEqual(report.steps[0]["status"], "queued")
        self.assertEqual(self.env.calls["draft"], 1)
        self.assertEqual(len(self.env.drafts), 1)
        self.assertEqual(self.env.published, [])
        self.assertEqual(len(self.env.queue.pending()), 1)
        item = self.env.queue.get(report.queue_ids[0])
        self.assertIs(item.side_effect, SideEffect.DRAFT_WRITE)
        self.assertEqual(self.env.audit.records[0]["status"], "queued")
        self.assertEqual(self.env.audit.records[0]["queue_id"], item.queue_id)

    def test_external_send_never_calls_handler(self):
        report = self.env.run(send_step(group="g-9"))
        self.assertEqual(report.steps[0]["status"], "queued")
        self.assertEqual(self.env.calls["send"], 0)
        self.assertEqual(len(self.env.queue.pending()), 1)
        item = self.env.queue.get(report.queue_ids[0])
        self.assertIs(item.side_effect, SideEffect.EXTERNAL_SEND)
        self.assertIn("复核队列", self.env.audit.records[0]["output_summary"])

    def test_direct_invocation_of_external_send_is_refused(self):
        with self.assertRaises(DirectExecutionForbidden):
            self.env.runtime.invoke_direct("mail.send", {"group": "g-1"})
        self.assertEqual(self.env.calls["send"], 0)

    def test_registry_rejects_external_send_declared_as_auto(self):
        registry = self.env.registry
        with self.assertRaises(RegistrationError):
            registry.register(
                ToolSpec(
                    tool_name="mail.bulk.send",
                    side_effect=SideEffect.EXTERNAL_SEND,
                    dispatch_mode=DispatchMode.AUTO,
                    permission_point="mail.bulk.send",
                    input_schema={"type": "object", "properties": {}},
                ),
                lambda payload, context: None,
            )

    def test_registry_rejects_draft_write_declared_as_auto(self):
        with self.assertRaises(RegistrationError):
            self.env.registry.register(
                ToolSpec(
                    tool_name="draft.auto",
                    side_effect=SideEffect.DRAFT_WRITE,
                    dispatch_mode=DispatchMode.AUTO,
                    permission_point="draft.auto",
                    input_schema={"type": "object", "properties": {}},
                ),
                lambda payload, context: None,
            )

    def test_registry_rejects_duplicate_name(self):
        with self.assertRaises(RegistrationError):
            self.env.registry.register(
                ToolSpec(
                    tool_name="data.read",
                    side_effect=SideEffect.READ_ONLY,
                    dispatch_mode=DispatchMode.AUTO,
                    permission_point="data.read",
                    input_schema={"type": "object", "properties": {}},
                ),
                lambda payload, context: None,
            )

    def test_registry_rejects_schema_without_object_type(self):
        with self.assertRaises(ValueError):
            ToolSpec(
                tool_name="data.bad",
                side_effect=SideEffect.READ_ONLY,
                dispatch_mode=DispatchMode.AUTO,
                permission_point="data.read",
                input_schema={"type": "array"},
            )

    def test_unregistered_tool_is_denied_and_traced(self):
        report = self.env.run(env_step("unknown.tool"))
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "tool_not_registered")
        step = self.env.audit.records[0]
        self.assertEqual(step["tool_name"], "unknown.tool")
        self.assertEqual(step["deny_code"], "tool_not_registered")
        self.assertEqual(step["status"], "denied")
        summary = self.env.audit.records[-1]
        self.assertEqual(summary["tool_name"], "run.summary")
        self.assertEqual(summary["status"], "denied")
        self.assertEqual(summary["deny_code"], "tool_not_registered")

    def test_handler_error_is_failed_and_traced(self):
        report = self.env.run(env_step("data.boom"))
        self.assertEqual(report.status, "failed")
        self.assertEqual(report.deny_code, "tool_error")
        self.assertEqual(self.env.calls["boom"], 1)
        self.assertEqual(self.env.audit.records[0]["status"], "failed")
        self.assertEqual(self.env.audit.records[-1]["tool_name"], "run.summary")
        self.assertEqual(self.env.audit.records[-1]["status"], "failed")

    def test_max_steps_is_enforced_before_any_tool_runs(self):
        agent = self.env.agent
        limited = type(agent)(**{**agent.__dict__, "max_steps": 1})
        report = self.env.run(read_step(id="a"), read_step(id="b"), agent=limited)
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "max_steps_exceeded")
        self.assertEqual(self.env.calls["read"], 0)

    def test_token_budget_stops_later_steps(self):
        agent = self.env.agent
        limited = type(agent)(**{**agent.__dict__, "token_budget": 100})
        first = type(read_step())(**{**read_step().__dict__, "tokens_in": 80})
        second = type(read_step())(**{**read_step().__dict__, "tokens_in": 80})
        report = self.env.run(first, second, agent=limited)
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "token_budget_exceeded")
        self.assertEqual(len(report.steps), 1)

    def test_run_timeout_stops_execution(self):
        self.env.runtime._clock = SequenceClock([0.0, 200.0])
        report = self.env.run(read_step(id="a"))
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "run_timeout")
        self.assertEqual(self.env.calls["read"], 0)
        summary = self.env.audit.records[-1]
        self.assertEqual(summary["tool_name"], "run.summary")
        self.assertEqual(summary["status"], "denied")
        self.assertEqual(summary["deny_code"], "run_timeout")
        self.assertEqual(summary["tokens_in"], 0)
        self.assertEqual(summary["tokens_out"], 0)
        self.assertEqual(summary["duration_ms"], 200000)

    def test_toolspec_uses_tool_name_field(self):
        spec = self.env.registry.get("data.read")
        self.assertEqual(spec.tool_name, "data.read")
        self.assertNotIn("name", spec.__dataclass_fields__)

def env_step(name):
    from reference.models import StepRequest

    return StepRequest(name, {})


if __name__ == "__main__":
    unittest.main()
