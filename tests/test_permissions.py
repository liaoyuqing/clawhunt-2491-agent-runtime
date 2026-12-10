"""AC1 权限继承：求交、org/site 作用域、越权留痕。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env, ORG, SITE, draft_step, read_step  # noqa: E402
from reference.models import Principal  # noqa: E402
from reference.permissions import effective_permission_points  # noqa: E402


class PermissionTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def test_effective_points_are_intersection(self):
        wide = Principal("user-x", ORG, SITE, frozenset({"data.read", "draft.write", "mail.send", "admin.all"}))
        effective = effective_permission_points(self.env.agent, wide)
        self.assertEqual(effective, frozenset({"data.read", "draft.write", "mail.send"}))
        self.assertNotIn("admin.all", effective)

    def test_agent_point_missing_on_initiator_is_not_inherited(self):
        narrow = Principal("user-y", ORG, SITE, frozenset({"data.read"}))
        effective = effective_permission_points(self.env.agent, narrow)
        self.assertEqual(effective, frozenset({"data.read"}))

    def test_tool_not_declared_is_denied(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "tools": ("data.read",)})
        report = self.env.run(draft_step(amount=1), agent=agent)
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "tool_not_declared")
        self.assertEqual(self.env.calls["draft"], 0)

    def test_org_out_of_scope_is_denied_first(self):
        outsider = Principal("user-out", "org-other", SITE, frozenset())
        report = self.env.run(read_step(id="a"), principal=outsider)
        self.assertEqual(report.deny_code, "org_out_of_scope")
        self.assertEqual(self.env.audit.records[-1]["deny_code"], "org_out_of_scope")

    def test_site_out_of_scope_is_denied(self):
        other_site = Principal("user-s", ORG, "site-other", frozenset({"data.read"}))
        report = self.env.run(read_step(id="a"), principal=other_site)
        self.assertEqual(report.deny_code, "site_out_of_scope")

    def test_agent_without_site_restriction_accepts_any_site(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "allowed_sites": ()})
        other_site = Principal("user-s", ORG, "site-any", frozenset({"data.read"}))
        report = self.env.run(read_step(id="a"), agent=agent, principal=other_site)
        self.assertEqual(report.status, "completed")

    def test_missing_permission_point_is_denied_and_traced(self):
        no_points = Principal("user-n", ORG, SITE, frozenset())
        report = self.env.run(read_step(id="a"), principal=no_points)
        self.assertEqual(report.deny_code, "permission_missing")
        record = self.env.audit.records[-1]
        self.assertEqual(record["status"], "denied")
        self.assertEqual(record["deny_code"], "permission_missing")
        self.assertEqual(record["permission_point"], "data.read")
        self.assertEqual(record["actor_id"], "user-n")
        self.assertEqual(record["org_id"], ORG)

    def test_denial_stops_remaining_steps(self):
        no_points = Principal("user-n", ORG, SITE, frozenset())
        report = self.env.run(read_step(id="a"), read_step(id="b"), principal=no_points)
        self.assertEqual(len(report.steps), 1)
        self.assertEqual(self.env.calls["read"], 0)

    def test_denied_step_does_not_create_queue_item(self):
        no_points = Principal("user-n", ORG, SITE, frozenset())
        self.env.run(draft_step(amount=1), principal=no_points)
        self.assertEqual(len(self.env.queue.pending()), 0)


if __name__ == "__main__":
    unittest.main()
