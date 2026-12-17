"""复核队列：external_send 与 draft_write 的唯一人工出口。

状态机固定为 pending -> approved | rejected，approved -> executing -> executed | failed；
rejected、executed 与 failed 是终态，执行至多一次。执行认领（approved -> executing）与
状态迁移都在同一把锁内完成，handler 在锁外调用，避免并发审批/执行导致二次外发；
执行失败落到 FAILED 终态，不回退到 approved，因此不会被自动或人工重试。
审批人与发起人不能是同一人，审批权限点与执行权限点分离，保证"能发起"不等于"能放行"。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping

from .audit import AuditLog, build_record, digest, summarise, utc_now
from .models import AgentSpec, ExecutionContext, Principal, QueueStatus, SideEffect, ToolSpec
from .registry import ToolRegistry

APPROVE_SUFFIX = ".approve"


class QueueError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code + (": " + detail if detail else ""))
        self.code = code
        self.detail = detail


class QueueStateError(QueueError):
    pass


class ReviewExecutionError(RuntimeError):
    pass


@dataclass
class ReviewItem:
    queue_id: str
    run_id: str
    step_index: int
    agent_id: str
    tool_name: str
    side_effect: SideEffect
    dispatch_mode: str
    permission_point: str
    payload: Mapping[str, Any]
    initiator_id: str
    org_id: str
    site_id: str | None
    model_alias: str
    input_digest: str
    input_summary: str
    status: QueueStatus = QueueStatus.PENDING
    created_at: str = field(default_factory=utc_now)
    decided_at: str | None = None
    decided_by: str | None = None
    decision_note: str = ""
    execution_started_at: str | None = None
    executed_at: str | None = None
    result_digest: str | None = None


class ReviewQueue:
    """队列只负责状态与出口；它不决定等级，等级由注册表固定。

    所有状态检查与状态迁移都在同一把可重入锁内完成；handler 调用放在锁外，
    这样"检查 approved + 置 executing"是原子的，并发调用只有一个能认领成功。
    """

    def __init__(self, registry: ToolRegistry, audit: AuditLog) -> None:
        self._registry = registry
        self._audit = audit
        self._items: dict[str, ReviewItem] = {}
        self._lock = threading.RLock()

    def create(
        self,
        *,
        run_id: str,
        step_index: int,
        agent: AgentSpec,
        principal: Principal,
        spec: ToolSpec,
        payload: Mapping[str, Any],
    ) -> ReviewItem:
        with self._lock:
            item = ReviewItem(
                queue_id="rq-" + uuid.uuid4().hex[:10],
                run_id=run_id,
                step_index=step_index,
                agent_id=agent.agent_id,
                tool_name=spec.tool_name,
                side_effect=spec.side_effect,
                dispatch_mode=spec.dispatch_mode.value,
                permission_point=spec.permission_point,
                payload=dict(payload),
                initiator_id=principal.actor_id,
                org_id=principal.org_id,
                site_id=principal.site_id,
                model_alias=agent.model_alias,
                input_digest=digest(payload),
                input_summary=summarise(payload),
            )
            self._items[item.queue_id] = item
            return item

    def get(self, queue_id: str) -> ReviewItem:
        with self._lock:
            if queue_id not in self._items:
                raise QueueError("queue_item_missing", queue_id)
            return self._items[queue_id]

    def pending(self) -> list[ReviewItem]:
        with self._lock:
            return [item for item in self._items.values() if item.status is QueueStatus.PENDING]

    def counts(self) -> dict[str, int]:
        with self._lock:
            result = {status.value: 0 for status in QueueStatus}
            for item in self._items.values():
                result[item.status.value] += 1
            return result

    def approve(self, queue_id: str, approver: Principal) -> ReviewItem:
        with self._lock:
            item = self.get(queue_id)
            self._guard(item, approver)
            item.status = QueueStatus.APPROVED
            item.decided_at = utc_now()
            item.decided_by = approver.actor_id
            self._record(item, "approved", approver_id=approver.actor_id, output_summary="复核通过，等待执行")
            return item

    def reject(self, queue_id: str, approver: Principal, reason: str = "") -> ReviewItem:
        with self._lock:
            item = self.get(queue_id)
            self._guard(item, approver)
            item.status = QueueStatus.REJECTED
            item.decided_at = utc_now()
            item.decided_by = approver.actor_id
            item.decision_note = reason[:200]
            self._record(item, "rejected", approver_id=approver.actor_id, output_summary=item.decision_note)
            return item

    def execute(self, queue_id: str) -> Any:
        """只有 approved 的条目可以执行；认领成功后状态立即变为 executing。

        认领与状态迁移在锁内，handler 在锁外调用；失败落到 FAILED 终态，不重试。
        """

        started = time.monotonic()
        item = self._claim(queue_id)
        context = ExecutionContext(
            run_id=item.run_id,
            step_index=item.step_index,
            agent_id=item.agent_id,
            publish=True,
            queue_id=item.queue_id,
        )
        try:
            result = self._registry.handler(item.tool_name)(item.payload, context)
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            with self._lock:
                item.status = QueueStatus.FAILED
                item.result_digest = None
                self._record(
                    item,
                    "failed",
                    approver_id=item.decided_by,
                    deny_code="execution_failed",
                    output_summary=type(exc).__name__,
                    duration_ms=duration_ms,
                )
            raise ReviewExecutionError("复核执行失败: " + item.queue_id) from exc
        duration_ms = int((time.monotonic() - started) * 1000)
        with self._lock:
            item.status = QueueStatus.EXECUTED
            item.executed_at = utc_now()
            item.result_digest = digest(result)
            self._record(
                item,
                "executed",
                approver_id=item.decided_by,
                output_value=result,
                duration_ms=duration_ms,
            )
        return result

    def _claim(self, queue_id: str) -> ReviewItem:
        """锁内完成"检查 approved + 置 executing + 记 executing 审计"，返回已认领条目。"""

        with self._lock:
            item = self.get(queue_id)
            if item.status is not QueueStatus.APPROVED:
                raise QueueStateError("item_not_approved", item.status.value)
            item.status = QueueStatus.EXECUTING
            item.execution_started_at = utc_now()
            self._record(
                item,
                "executing",
                approver_id=item.decided_by,
                output_summary="人工确认，开始执行；执行至多一次",
            )
            return item

    def _guard(self, item: ReviewItem, approver: Principal) -> None:
        """拒绝也要留痕：先写 denied 审计，再抛错给调用方。"""

        try:
            self._guard_decision(item, approver)
        except QueueStateError as exc:
            self._record(
                item,
                "denied",
                approver_id=approver.actor_id,
                deny_code=exc.code,
                output_summary=exc.detail,
            )
            raise

    def _guard_decision(self, item: ReviewItem, approver: Principal) -> None:
        if item.status is not QueueStatus.PENDING:
            raise QueueStateError("item_not_pending", item.status.value)
        if approver.actor_id == item.initiator_id:
            raise QueueStateError("self_approval_forbidden", approver.actor_id)
        if approver.org_id != item.org_id:
            raise QueueStateError("approver_org_mismatch", approver.org_id)
        required = item.permission_point + APPROVE_SUFFIX
        if required not in approver.permission_points:
            raise QueueStateError("approver_permission_missing", required)

    def _record(
        self,
        item: ReviewItem,
        status: str,
        *,
        approver_id: str | None = None,
        output_value: Any = None,
        output_summary: str = "",
        deny_code: str | None = None,
        duration_ms: int = 0,
    ) -> dict[str, Any]:
        if output_value is not None:
            output_summary = summarise(output_value)
        now = utc_now()
        return self._audit.write(build_record(
            run_id=item.run_id,
            step_index=item.step_index,
            agent_id=item.agent_id,
            tool_name=item.tool_name,
            side_effect=item.side_effect.value,
            dispatch_mode=item.dispatch_mode,
            actor_id=item.initiator_id,
            org_id=item.org_id,
            site_id=item.site_id,
            permission_point=item.permission_point,
            input_digest=item.input_digest,
            input_summary=item.input_summary,
            output_digest=digest(output_value) if output_value is not None else None,
            output_summary=output_summary,
            status=status,
            deny_code=deny_code,
            queue_id=item.queue_id,
            approver_id=approver_id,
            tokens_in=0,
            tokens_out=0,
            duration_ms=duration_ms,
            started_at=now,
            ended_at=now,
            model_alias=item.model_alias,
        ))
