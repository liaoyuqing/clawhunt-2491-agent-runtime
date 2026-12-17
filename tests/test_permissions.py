"""AC1 权限继承：权限点求交、站点交集、双 org 一致、越权留痕。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env, ORG, SITE, SITE_B, SITES, draft_step, read_step  # noqa: E402
from reference.models import Principal  # noqa: E402
from reference.permissions import (  # noqa: E402
    DENY_ORG_MISMATCH,
    DENY_SITE_NOT_ALLOWED,
    effective_permission_points,
    resolve_scope,
)

INITIATOR_POINTS = frozenset({"data.read", "draft.write", "mail.send"})


def principal(actor_id="user-init-1", site=SITE, sites=None, points=INITIATOR_POINTS, org=ORG):
    return Principal(actor_id, org, site, points, SITES if sites is None else sites)


class PermissionPointTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def test_effective_points_are_intersection(self):
        wide = principal(points=frozenset({"data.read", "draft.write", "mail.send", "admin.all"}))
        effective = effective_permission_points(self.env.agent, wide)
        self.assertEqual(effective, frozenset({"data.read", "draft.write", "mail.send"}))
        self.assertNotIn("admin.all", effective)

    def test_agent_point_missing_on_initiator_is_not_inherited(self):
        narrow = principal(points=frozenset({"data.read"}))
        effective = effective_permission_points(self.env.agent, narrow)
        self.assertEqual(effective, frozenset({"data.read"}))

    def test_tool_not_declared_is_denied(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "tools": ("data.read",)})
        report = self.env.run(draft_step(amount=1), agent=agent)
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, "tool_not_declared")
        self.assertEqual(self.env.calls["draft"], 0)

    def test_missing_permission_point_is_denied_and_traced(self):
        no_points = principal(actor_id="user-n", points=frozenset())
        report = self.env.run(read_step(id="a"), principal=no_points)
        self.assertEqual(report.deny_code, "permission_missing")
        record = self.env.audit.records[0]
        self.assertEqual(record["status"], "denied")
        self.assertEqual(record["deny_code"], "permission_missing")
        self.assertEqual(record["permission_point"], "data.read")
        self.assertEqual(record["actor_id"], "user-n")
        self.assertEqual(record["org_id"], ORG)


class ScopeIntersectionTest(unittest.TestCase):
    """站点判定 = 发起人 allowed_sites ∩ Agent allowed_sites，空集即全部拒绝。"""

    def setUp(self):
        self.env = Env()

    def test_resolve_scope_returns_intersection_only(self):
        grant = resolve_scope(principal(sites=frozenset({SITE, SITE_B})), self.env.agent, SITE)
        self.assertTrue(grant.allowed)
        self.assertEqual(grant.allowed_sites, frozenset({SITE}))
        self.assertEqual(grant.requested_site, SITE)

    def test_empty_agent_sites_denies_and_is_not_unrestricted(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "allowed_sites": ()})
        report = self.env.run(read_step(id="a"), agent=agent)
        self.assertEqual(report.status, "denied")
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)
        self.assertEqual(self.env.calls["read"], 0)
        grant = resolve_scope(self.env.principal, agent, SITE)
        self.assertFalse(grant.allowed)
        self.assertEqual(grant.allowed_sites, frozenset())

    def test_empty_principal_sites_denies_even_when_agent_allows(self):
        nobody = principal(sites=frozenset())
        report = self.env.run(read_step(id="a"), principal=nobody)
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)
        self.assertEqual(self.env.calls["read"], 0)

    def test_site_outside_intersection_is_denied(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "allowed_sites": (SITE_B,)})
        report = self.env.run(read_step(id="a"), agent=agent)
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)
        grant = resolve_scope(self.env.principal, agent, SITE)
        self.assertEqual(grant.allowed_sites, frozenset())

    def test_requested_site_without_principal_grant_is_denied(self):
        only_b = principal(actor_id="user-b", site=SITE, sites=frozenset({SITE_B}))
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "allowed_sites": (SITE, SITE_B)})
        report = self.env.run(read_step(id="a"), agent=agent, principal=only_b)
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)
        self.assertEqual(self.env.calls["read"], 0)

    def test_intersection_hit_is_allowed_end_to_end(self):
        agent = type(self.env.agent)(**{**self.env.agent.__dict__, "allowed_sites": (SITE, SITE_B)})
        wider = principal(sites=frozenset({SITE, SITE_B}))
        report = self.env.run(read_step(id="a"), agent=agent, principal=wider)
        self.assertEqual(report.status, "completed")
        self.assertEqual(self.env.calls["read"], 1)
        self.assertEqual(self.env.audit.records[0]["site_id"], SITE)

    def test_org_mismatch_is_denied_before_site(self):
        outsider = principal(actor_id="user-out", org="org-other", sites=frozenset({SITE}))
        report = self.env.run(read_step(id="a"), principal=outsider)
        self.assertEqual(report.deny_code, DENY_ORG_MISMATCH)
        record = self.env.audit.records[0]
        self.assertEqual(record["deny_code"], DENY_ORG_MISMATCH)
        self.assertEqual(record["status"], "denied")
        self.assertEqual(record["org_id"], "org-other")

    def test_missing_requested_site_is_denied(self):
        no_site = principal(actor_id="user-hq", site=None)
        report = self.env.run(read_step(id="a"), principal=no_site)
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)

    def test_denial_writes_one_step_record_plus_one_run_summary(self):
        report = self.env.run(read_step(id="a"), principal=principal(sites=frozenset()))
        self.assertEqual(report.deny_code, DENY_SITE_NOT_ALLOWED)
        self.assertEqual(len(self.env.audit.records), 2)
        record = self.env.audit.records[0]
        self.assertEqual(record["status"], "denied")
        self.assertEqual(record["deny_code"], DENY_SITE_NOT_ALLOWED)
        self.assertEqual(record["tool_name"], "data.read")
        self.assertEqual(record["step_index"], 1)
        summary = self.env.audit.records[1]
        self.assertEqual(summary["tool_name"], "run.summary")
        self.assertEqual(summary["step_index"], 0)
        self.assertEqual(summary["status"], "denied")
        self.assertEqual(summary["deny_code"], DENY_SITE_NOT_ALLOWED)
        self.assertIsInstance(summary["duration_ms"], int)
        self.assertGreaterEqual(summary["duration_ms"], 0)
        self.assertEqual(summary["tokens_in"], 0)
        self.assertEqual(summary["tokens_out"], 0)

    def test_denied_step_does_not_create_queue_item(self):
        self.env.run(draft_step(amount=1), principal=principal(points=frozenset()))
        self.assertEqual(len(self.env.queue.pending()), 0)
        self.assertEqual(self.env.calls["draft"], 0)

    def test_denial_stops_remaining_steps(self):
        report = self.env.run(
            read_step(id="a"),
            read_step(id="b"),
            principal=principal(points=frozenset()),
        )
        self.assertEqual(len(report.steps), 1)
        self.assertEqual(self.env.calls["read"], 0)


if __name__ == "__main__":
    unittest.main()
