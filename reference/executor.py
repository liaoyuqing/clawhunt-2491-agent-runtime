"""分级执行器：按副作用等级选择执行路径。

三条路径互斥且由注册表固定：read_only 直接执行；draft_write 只写草稿后再入队；
external_send 连 handler 都不会被调用，只建队列条目。任何越权、未登记、超时、
超额都 fail-closed，并写一条 denied 审计；每次运行结束（含正常完成与拒绝）
另追加唯一一行 tool_name=run.summary 的运行级汇总，step_index=0。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Mapping, Sequence

from .audit import AuditLog, build_record, digest, summarise, utc_now
from .models import (
    AgentSpec,
    ExecutionContext,
    Principal,
    RunReport,
    SideEffect,
    StepRequest,
    StepStatus,
    ToolSpec,
)
from .permissions import check
from .queue import ReviewQueue
from .registry import ToolRegistry, UnknownTool


class AgentRuntime:
    """一次运行对应一个 run_id；步骤序号从 1 开始，审计与返回值共用同一编号。

    每次 run 返回前写唯一一行 run.summary（step_index=0）：status 取运行终态，
    tokens_in/out 取本次运行此前所有审计行的合计，duration_ms 取整次运行单调时钟差。
    """

    def __init__(
        self,
        registry: ToolRegistry,
        audit: AuditLog,
        queue: ReviewQueue,
        clock: Any = time.monotonic,
    ) -> None:
        self._registry = registry
        self._audit = audit
        self._queue = queue
        self._clock = clock

    def run(self, agent: AgentSpec, principal: Principal, steps: Sequence[StepRequest]) -> RunReport:
        run_id = "run-" + uuid.uuid4().hex[:12]
        report = RunReport(run_id=run_id, status="completed", steps=[], queue_ids=[])
        run_started = self._clock()
        run_started_at = utc_now()
        if len(steps) > agent.max_steps:
            self._record(
                run_id=run_id,
                step_index=0,
                agent=agent,
                principal=principal,
                tool_name="plan.rejected",
                status="denied",
                deny_code="max_steps_exceeded",
                output_summary="计划步数 " + str(len(steps)) + " 超过上限 " + str(agent.max_steps),
            )
            report.status = "denied"
            report.deny_code = "max_steps_exceeded"
            report.audit_count = self._finalize_run(report, agent, principal, run_started, run_started_at)
            return report
        deadline = run_started + float(agent.run_timeout_s)
        spent_tokens = 0
        for index, step in enumerate(steps, start=1):
            if self._clock() > deadline:
                self._abort(report, agent, principal, "run_timeout", index, agent.run_timeout_s)
                break
            spent_tokens += int(step.tokens_in) + int(step.tokens_out)
            if spent_tokens > agent.token_budget:
                self._abort(report, agent, principal, "token_budget_exceeded", index, spent_tokens)
                break
            status, queue_id, deny_code = self._step(
                run_id=run_id,
                index=index,
                step=step,
                agent=agent,
                principal=principal,
            )
            report.steps.append({
                "step_index": index,
                "tool_name": step.tool_name,
                "status": status.value,
                "queue_id": queue_id,
                "deny_code": deny_code,
            })
            if queue_id is not None:
                report.queue_ids.append(queue_id)
            if status in (StepStatus.DENIED, StepStatus.FAILED):
                report.status = status.value
                report.deny_code = deny_code
                break
        report.audit_count = self._finalize_run(report, agent, principal, run_started, run_started_at)
        return report

    def _finalize_run(
        self,
        report: RunReport,
        agent: AgentSpec,
        principal: Principal,
        run_started: float,
        run_started_at: str,
    ) -> int:
        """追加唯一一行 run.summary，复用既有 25 个字段，不新增字段。"""

        rows = self._audit.by_run(report.run_id)
        tokens_in = sum(int(row["tokens_in"] or 0) for row in rows)
        tokens_out = sum(int(row["tokens_out"] or 0) for row in rows)
        now = utc_now()
        duration_ms = int((self._clock() - run_started) * 1000)
        self._audit.write(build_record(
            run_id=report.run_id,
            step_index=0,
            agent_id=agent.agent_id,
            tool_name="run.summary",
            actor_id=principal.actor_id,
            org_id=principal.org_id,
            site_id=principal.site_id,
            output_summary=(
                "运行结束：" + report.status
                + "，steps=" + str(len(report.steps))
                + "，queue=" + str(len(report.queue_ids))
                + "，tokens=" + str(tokens_in + tokens_out)
            ),
            status=report.status,
            deny_code=report.deny_code,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_ms=duration_ms,
            started_at=run_started_at,
            ended_at=now,
            model_alias=agent.model_alias,
        ))
        return len(self._audit.by_run(report.run_id))

    def invoke_direct(self, tool_name: str, payload: Mapping[str, Any], *, run_id: str = "direct") -> Any:
        """供集成方与测试使用的直调入口；外发工具仍然在这里被拒绝。"""

        context = ExecutionContext(run_id=run_id, step_index=0, agent_id="direct")
        return self._registry.invoke(tool_name, payload, context)

    def _step(
        self,
        *,
        run_id: str,
        index: int,
        step: StepRequest,
        agent: AgentSpec,
        principal: Principal,
    ) -> tuple[StepStatus, str | None, str | None]:
        started_at = utc_now()
        started = self._clock()
        try:
            spec = self._registry.get(step.tool_name)
        except UnknownTool:
            self._record(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                tool_name=step.tool_name,
                status="denied",
                deny_code="tool_not_registered",
                input_value=step.payload,
                output_summary="工具未在注册表登记，拒绝执行",
                started_at=started_at,
                started=started,
            )
            return StepStatus.DENIED, None, "tool_not_registered"
        decision = check(agent, principal, spec)
        if not decision.allowed:
            self._record(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                tool_name=step.tool_name,
                spec=spec,
                status="denied",
                deny_code=decision.code,
                input_value=step.payload,
                output_summary=decision.detail,
                started_at=started_at,
                started=started,
            )
            return StepStatus.DENIED, None, decision.code
        try:
            return self._dispatch(
                run_id=run_id,
                index=index,
                step=step,
                agent=agent,
                principal=principal,
                spec=spec,
                started_at=started_at,
                started=started,
                tokens_in=step.tokens_in,
                tokens_out=step.tokens_out,
            )
        except Exception as exc:
            self._record(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                tool_name=step.tool_name,
                spec=spec,
                status="failed",
                deny_code="tool_error",
                input_value=step.payload,
                output_summary=type(exc).__name__,
                started_at=started_at,
                started=started,
            )
            return StepStatus.FAILED, None, "tool_error"

    def _dispatch(
        self,
        *,
        run_id: str,
        index: int,
        step: StepRequest,
        agent: AgentSpec,
        principal: Principal,
        spec: ToolSpec,
        started_at: str,
        started: float,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> tuple[StepStatus, str | None, str | None]:
        if spec.side_effect is SideEffect.EXTERNAL_SEND:
            # 外发工具在任何情况下都不调用 handler，只落队列等待人工确认。
            item = self._queue.create(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                spec=spec,
                payload=step.payload,
            )
            self._record(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                tool_name=step.tool_name,
                spec=spec,
                status="queued",
                input_value=step.payload,
                output_summary="外发请求已进入复核队列，未执行外发",
                queue_id=item.queue_id,
                started_at=started_at,
                started=started,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            )
            return StepStatus.QUEUED, item.queue_id, None
        context = ExecutionContext(run_id=run_id, step_index=index, agent_id=agent.agent_id)
        result = self._registry.invoke(step.tool_name, step.payload, context)
        if spec.side_effect is SideEffect.DRAFT_WRITE:
            item = self._queue.create(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                spec=spec,
                payload=step.payload,
            )
            self._record(
                run_id=run_id,
                step_index=index,
                agent=agent,
                principal=principal,
                tool_name=step.tool_name,
                spec=spec,
                status="queued",
                input_value=step.payload,
                output_value=result,
                output_summary="草稿已生成并进入复核队列",
                queue_id=item.queue_id,
                started_at=started_at,
                started=started,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            )
            return StepStatus.QUEUED, item.queue_id, None
        self._record(
            run_id=run_id,
            step_index=index,
            agent=agent,
            principal=principal,
            tool_name=step.tool_name,
            spec=spec,
            status="success",
            input_value=step.payload,
            output_value=result,
            started_at=started_at,
            started=started,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        return StepStatus.SUCCESS, None, None

    def _abort(self, report: RunReport, agent: AgentSpec, principal: Principal, code: str, index: int, value: Any) -> None:
        self._record(
            run_id=report.run_id,
            step_index=index,
            agent=agent,
            principal=principal,
            tool_name="plan.aborted",
            status="denied",
            deny_code=code,
            output_summary="运行终止: " + code + "=" + str(value),
        )
        report.status = "denied"
        report.deny_code = code

    def _record(
        self,
        *,
        run_id: str,
        step_index: int,
        agent: AgentSpec,
        principal: Principal,
        tool_name: str,
        status: str,
        spec: ToolSpec | None = None,
        input_value: Any = None,
        output_value: Any = None,
        output_summary: str = "",
        deny_code: str | None = None,
        queue_id: str | None = None,
        started_at: str | None = None,
        started: float | None = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> dict[str, Any]:
        now = utc_now()
        duration = 0
        if started is not None:
            duration = int((self._clock() - started) * 1000)
        if output_value is not None:
            output_summary = summarise(output_value)
        return self._audit.write(build_record(
            run_id=run_id,
            step_index=step_index,
            agent_id=agent.agent_id,
            tool_name=tool_name,
            side_effect=spec.side_effect.value if spec is not None else None,
            dispatch_mode=spec.dispatch_mode.value if spec is not None else None,
            actor_id=principal.actor_id,
            org_id=principal.org_id,
            site_id=principal.site_id,
            permission_point=spec.permission_point if spec is not None else None,
            input_digest=digest(input_value) if input_value is not None else None,
            input_summary=summarise(input_value),
            output_digest=digest(output_value) if output_value is not None else None,
            output_summary=output_summary,
            status=status,
            deny_code=deny_code,
            queue_id=queue_id,
            approver_id=None,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_ms=duration,
            started_at=started_at or now,
            ended_at=now,
            model_alias=agent.model_alias,
        ))
