"""AC2：复核队列状态机 pending -> approved/rejected，approved -> executing -> executed/failed。"""

import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from support import Env, SITE, SITES, send_step  # noqa: E402
from reference.models import Principal, QueueStatus  # noqa: E402
from reference.queue import QueueError, QueueStateError, ReviewExecutionError  # noqa: E402


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        report = self.env.run(send_step(group="g-1"))
        self.item = self.env.queue.get(report.queue_ids[0])

    def test_new_item_is_pending(self):
        self.assertIs(self.item.status, QueueStatus.PENDING)
        self.assertIsNone(self.item.decided_by)

    def test_approve_then_execute(self):
        self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        self.assertIs(self.item.status, QueueStatus.APPROVED)
        self.assertEqual(self.item.decided_by, "user-review-1")
        result = self.env.queue.execute(self.item.queue_id)
        self.assertTrue(result["sent"])
        self.assertIs(self.item.status, QueueStatus.EXECUTED)
        self.assertEqual(self.env.calls["send"], 1)
        statuses = [record["status"] for record in self.env.audit.records]
        self.assertEqual(statuses, ["queued", "completed", "approved", "executing", "executed"])

    def test_execute_before_approve_is_refused(self):
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.execute(self.item.queue_id)
        self.assertEqual(ctx.exception.code, "item_not_approved")
        self.assertEqual(self.env.calls["send"], 0)

    def test_second_approve_is_refused(self):
        self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        self.assertEqual(ctx.exception.code, "item_not_pending")

    def test_self_approval_is_refused_and_traced(self):
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.approve(self.item.queue_id, self.env.principal)
        self.assertEqual(ctx.exception.code, "self_approval_forbidden")
        self.assertEqual(self.env.audit.records[-1]["deny_code"], "self_approval_forbidden")
        self.assertIs(self.item.status, QueueStatus.PENDING)

    def test_approver_without_approve_point_is_refused(self):
        auditor = Principal("user-audit", "org-test-001", SITE, frozenset(), SITES)
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.approve(self.item.queue_id, auditor)
        self.assertEqual(ctx.exception.code, "approver_permission_missing")
        self.assertEqual(self.env.audit.records[-1]["deny_code"], "approver_permission_missing")

    def test_approver_from_other_org_is_refused(self):
        outsider = Principal(
            "user-out", "org-other", SITE, frozenset({"mail.send.approve"}), SITES
        )
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.approve(self.item.queue_id, outsider)
        self.assertEqual(ctx.exception.code, "approver_org_mismatch")

    def test_reject_is_terminal(self):
        self.env.queue.reject(self.item.queue_id, self.env.reviewer, "金额与合同不符")
        self.assertIs(self.item.status, QueueStatus.REJECTED)
        with self.assertRaises(QueueStateError):
            self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        with self.assertRaises(QueueStateError):
            self.env.queue.execute(self.item.queue_id)
        self.assertEqual(self.env.calls["send"], 0)

    def test_failed_execution_is_terminal_and_not_retryable(self):
        def boom(payload, context):
            self.env.calls["send"] += 1
            raise RuntimeError("channel down")

        self.env.registry._tools["mail.send"] = (self.env.registry.get("mail.send"), boom)
        self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        with self.assertRaises(ReviewExecutionError):
            self.env.queue.execute(self.item.queue_id)
        self.assertIs(self.item.status, QueueStatus.FAILED)
        self.assertEqual(self.env.audit.records[-1]["status"], "failed")
        self.assertEqual(self.env.audit.records[-1]["deny_code"], "execution_failed")
        with self.assertRaises(QueueStateError) as ctx:
            self.env.queue.execute(self.item.queue_id)
        self.assertEqual(ctx.exception.code, "item_not_approved")
        self.assertEqual(self.env.calls["send"], 1)
        statuses = [record["status"] for record in self.env.audit.records]
        self.assertEqual(statuses, ["queued", "completed", "approved", "executing", "failed"])

    def test_execute_is_at_most_once_under_concurrent_calls(self):
        barrier = threading.Barrier(2)
        entered = threading.Event()
        release = threading.Event()

        def slow_send(payload, context):
            self.env.calls["send"] += 1
            entered.set()
            release.wait(5)
            return {"sent": True}

        self.env.registry._tools["mail.send"] = (self.env.registry.get("mail.send"), slow_send)
        self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        outcomes: list[str] = []

        def attempt() -> None:
            barrier.wait(5)
            try:
                self.env.queue.execute(self.item.queue_id)
                outcomes.append("ok")
            except QueueStateError as exc:
                outcomes.append(exc.code)

        first = threading.Thread(target=attempt)
        second = threading.Thread(target=attempt)
        first.start()
        second.start()
        self.assertTrue(entered.wait(5), "handler 未被调用")
        release.set()
        first.join(5)
        second.join(5)
        self.assertEqual(sorted(outcomes), ["item_not_approved", "ok"])
        self.assertEqual(self.env.calls["send"], 1)
        self.assertIs(self.item.status, QueueStatus.EXECUTED)

    def test_execution_started_audit_is_written(self):
        self.env.queue.approve(self.item.queue_id, self.env.reviewer)
        self.env.queue.execute(self.item.queue_id)
        started = [r for r in self.env.audit.records if r["status"] == "executing"]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["queue_id"], self.item.queue_id)
        self.assertIsNone(started[0]["deny_code"])
        self.assertIn("至多一次", started[0]["output_summary"])

    def test_missing_queue_id(self):
        with self.assertRaises(QueueError):
            self.env.queue.get("rq-missing")

    def test_counts_and_pending_views(self):
        self.assertEqual(self.env.queue.counts()["pending"], 1)
        self.assertEqual(len(self.env.queue.pending()), 1)
        self.env.queue.reject(self.item.queue_id, self.env.reviewer)
        self.assertEqual(self.env.queue.counts()["rejected"], 1)
        self.assertEqual(self.env.queue.pending(), [])


if __name__ == "__main__":
    unittest.main()
