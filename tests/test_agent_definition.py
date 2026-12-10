"""AC1：Agent 定义的字段、默认值与边界校验。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env  # noqa: E402
from reference.models import (  # noqa: E402
    DEFAULT_MAX_STEPS,
    DEFAULT_RUN_TIMEOUT_S,
    DEFAULT_TOKEN_BUDGET,
    AgentSpec,
)


def make_agent(**kwargs):
    base = {
        "agent_id": "demo-agent",
        "purpose": "演示",
        "org_id": "org-1",
        "model_alias": "m1",
        "tools": ("data.read",),
        "permission_points": frozenset({"data.read"}),
    }
    base.update(kwargs)
    return AgentSpec(**base)


class AgentDefinitionTest(unittest.TestCase):
    def test_defaults_match_platform_limits(self):
        agent = make_agent()
        self.assertEqual(agent.max_steps, DEFAULT_MAX_STEPS)
        self.assertEqual(agent.max_steps, 10)
        self.assertEqual(agent.run_timeout_s, DEFAULT_RUN_TIMEOUT_S)
        self.assertEqual(agent.run_timeout_s, 120.0)
        self.assertEqual(agent.token_budget, DEFAULT_TOKEN_BUDGET)

    def test_explicit_limits_are_kept(self):
        agent = make_agent(max_steps=3, run_timeout_s=30.0, token_budget=4096)
        self.assertEqual(agent.max_steps, 3)
        self.assertEqual(agent.run_timeout_s, 30.0)
        self.assertEqual(agent.token_budget, 4096)

    def test_reject_max_steps_out_of_range(self):
        with self.assertRaises(ValueError):
            make_agent(max_steps=0)
        with self.assertRaises(ValueError):
            make_agent(max_steps=51)

    def test_reject_timeout_out_of_range(self):
        with self.assertRaises(ValueError):
            make_agent(run_timeout_s=0.5)
        with self.assertRaises(ValueError):
            make_agent(run_timeout_s=601)

    def test_reject_empty_tool_list(self):
        with self.assertRaises(ValueError):
            make_agent(tools=())

    def test_reject_bad_agent_id(self):
        with self.assertRaises(ValueError):
            make_agent(agent_id="Agent_Upper")

    def test_reject_tool_without_namespace(self):
        with self.assertRaises(ValueError):
            make_agent(tools=("nodot",))

    def test_reject_empty_purpose(self):
        with self.assertRaises(ValueError):
            make_agent(purpose="   ")

    def test_reject_empty_site_entry(self):
        with self.assertRaises(ValueError):
            make_agent(allowed_sites=("",))

    def test_runtime_accepts_well_formed_agent(self):
        env = Env()
        report = env.run(env.step("data.read", id="ACC-9"))
        self.assertEqual(report.status, "completed")
        self.assertEqual(env.calls["read"], 1)


if __name__ == "__main__":
    unittest.main()
