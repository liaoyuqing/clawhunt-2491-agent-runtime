"""参考实现演示：三类工具、三种行为、一份审计。

运行：python -m reference.demo
输出：每一轮的分级结果、复核队列状态机、审计 JSONL 与不变式自检。
不连接任何外部系统，不读取真实密钥，所有业务数据为演示用虚构数据。
"""

from __future__ import annotations

import json
import sys

from . import money
from .audit import AuditLog, utc_now
from .executor import AgentRuntime
from .models import (
    AgentSpec,
    DispatchMode,
    Principal,
    SideEffect,
    StepRequest,
    ToolSpec,
)
from .queue import QueueStateError, ReviewQueue
from .registry import RegistrationError, ToolRegistry

ORG_ID = "org-demo-001"
SITE_ID = "site-demo-east"


def build_ledger() -> money.ApprovedLedger:
    ledger = money.ApprovedLedger()
    ledger.add(money.LedgerEntry("LE-2026-0001", 128000, "CNY", approved=True))
    ledger.add(money.LedgerEntry("LE-2026-0002", 96050, "CNY", approved=False))
    return ledger


def build_registry(ledger: money.ApprovedLedger, state: dict) -> ToolRegistry:
    registry = ToolRegistry()

    def read_account(payload, context):
        return {"account_id": payload["account_id"], "stage": "renewal", "owner": "customer-success"}

    def draft_quote(payload, context):
        ref = money.MoneyRef(payload["ledger_entry_id"], payload["amount_minor"], payload["currency"])
        quote = money.build_quote_payload(ledger, ref, payload.get("template", "年度续约报价 {amount}"))
        if context.publish:
            state["published"].append(quote)
            return dict(quote, published=True)
        context.drafts.append(quote)
        return quote

    def send_mail(payload, context):
        state["send_calls"] += 1
        return {"sent": True, "channel": "mail", "recipient_group": payload["recipient_group"]}

    registry.register(
        ToolSpec(
            tool_name="crm.account.read",
            side_effect=SideEffect.READ_ONLY,
            dispatch_mode=DispatchMode.AUTO,
            permission_point="crm.account.read",
            input_schema={"type": "object", "required": ["account_id"], "properties": {"account_id": {"type": "string"}}},
            summary="只读查询客户账户",
        ),
        read_account,
    )
    registry.register(
        ToolSpec(
            tool_name="quote.draft.create",
            side_effect=SideEffect.DRAFT_WRITE,
            dispatch_mode=DispatchMode.DRAFT_ONLY,
            permission_point="quote.draft.write",
            input_schema={"type": "object", "required": ["ledger_entry_id"], "properties": {"ledger_entry_id": {"type": "string"}}},
            summary="按台账金额生成报价草稿",
        ),
        draft_quote,
    )
    registry.register(
        ToolSpec(
            tool_name="mail.external.send",
            side_effect=SideEffect.EXTERNAL_SEND,
            dispatch_mode=DispatchMode.REVIEW_ONLY,
            permission_point="mail.external.send",
            input_schema={"type": "object", "required": ["recipient_group"], "properties": {"recipient_group": {"type": "string"}}},
            summary="向外部收件方发送邮件",
        ),
        send_mail,
    )
    return registry


def build_agent() -> AgentSpec:
    return AgentSpec(
        agent_id="renewal-assistant",
        purpose="续约报价准备：查账户、生成草稿、提交外发申请",
        org_id=ORG_ID,
        model_alias="private-instruct-v2",
        tools=("crm.account.read", "quote.draft.create", "mail.external.send"),
        permission_points=frozenset({"crm.account.read", "quote.draft.write", "mail.external.send"}),
        allowed_sites=(SITE_ID,),
        max_steps=10,
        run_timeout_s=120.0,
        token_budget=20000,
    )


def print_audit(audit: AuditLog) -> None:
    print("")
    print("== 审计 JSONL（共 " + str(len(audit.records)) + " 条） ==")
    for record in audit.records:
        print(json.dumps(record, ensure_ascii=False, separators=(",", ":")))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except (OSError, ValueError):
            pass

    ledger = build_ledger()
    state = {"send_calls": 0, "published": []}
    registry = build_registry(ledger, state)
    audit = AuditLog()
    queue = ReviewQueue(registry, audit)
    runtime = AgentRuntime(registry, audit, queue)
    agent = build_agent()

    initiator = Principal(
        actor_id="user-sales-42",
        org_id=ORG_ID,
        site_id=SITE_ID,
        permission_points=frozenset({"crm.account.read", "quote.draft.write", "mail.external.send"}),
        allowed_sites=frozenset({SITE_ID}),
    )
    reviewer = Principal(
        actor_id="user-review-07",
        org_id=ORG_ID,
        site_id=SITE_ID,
        permission_points=frozenset({"quote.draft.write.approve", "mail.external.send.approve"}),
        allowed_sites=frozenset({SITE_ID}),
    )
    auditor = Principal(
        actor_id="user-audit-03",
        org_id=ORG_ID,
        site_id=SITE_ID,
        allowed_sites=frozenset({SITE_ID}),
    )

    print("== 1. 提交计划（3 步，全部在 Agent 声明范围内） ==")
    steps = [
        StepRequest("crm.account.read", {"account_id": "ACC-2026-0088"}, tokens_in=120, tokens_out=40),
        StepRequest(
            "quote.draft.create",
            {"ledger_entry_id": "LE-2026-0001", "amount_minor": 128000, "currency": "CNY"},
            tokens_in=180,
            tokens_out=90,
        ),
        StepRequest("mail.external.send", {"recipient_group": "customer-success"}, tokens_in=60, tokens_out=20),
    ]
    report = runtime.run(agent, initiator, steps)
    print("run_id=" + report.run_id + "  status=" + report.status)
    for step in report.steps:
        print(
            "step " + str(step["step_index"])
            + " | " + str(step["tool_name"])
            + " | " + str(step["status"])
            + " | queue=" + str(step["queue_id"])
        )
    print("外发 handler 实际调用次数: " + str(state["send_calls"]))
    print("人工批准前已发布草稿数: " + str(len(state["published"])))

    draft_item = queue.get(report.queue_ids[0])
    mail_item = queue.get(report.queue_ids[1])

    print("")
    print("== 2. 发起人自批被拒绝 ==")
    try:
        queue.approve(draft_item.queue_id, initiator)
    except QueueStateError as exc:
        print("拒绝码=" + exc.code + "（审批人与发起人相同）")

    print("")
    print("== 3. 无审批权限点的人被拒绝 ==")
    try:
        queue.approve(draft_item.queue_id, auditor)
    except QueueStateError as exc:
        print("拒绝码=" + exc.code + "（缺少 " + exc.detail + "）")

    print("")
    print("== 4. 复核人批准草稿并执行发布 ==")
    published_before_approval = len(state["published"])
    queue.approve(draft_item.queue_id, reviewer)
    published = queue.execute(draft_item.queue_id)
    print("草稿队列状态=" + draft_item.status.value + "  发布时间=" + str(published["published"]))
    print("已发布草稿数: " + str(len(state["published"])))

    print("")
    print("== 5. 外发条目在人工批准前保持 pending ==")
    send_calls_before_approval = state["send_calls"]
    print("外发队列状态=" + mail_item.status.value + "  send_calls=" + str(state["send_calls"]))
    queue.approve(mail_item.queue_id, reviewer)
    queue.execute(mail_item.queue_id)
    print("人工批准并执行后 外发队列状态=" + mail_item.status.value + "  send_calls=" + str(state["send_calls"]))

    print("")
    print("== 6. 注册期拒绝：外发工具声明为自动执行 ==")
    try:
        ToolRegistry().register(
            ToolSpec(
                tool_name="mail.bulk.send",
                side_effect=SideEffect.EXTERNAL_SEND,
                dispatch_mode=DispatchMode.AUTO,
                permission_point="mail.bulk.send",
                input_schema={"type": "object", "properties": {}},
            ),
            lambda payload, context: None,
        )
    except RegistrationError as exc:
        print("注册拒绝: " + str(exc))

    print_audit(audit)

    print("")
    print("== 7. 不变式自检 ==")
    checks = [
        ("人工批准前外发调用次数为 0", send_calls_before_approval == 0),
        ("人工批准前发布草稿数为 0", published_before_approval == 0),
        ("两个复核条目均已执行", draft_item.status.value == "executed" and mail_item.status.value == "executed"),
        ("审计覆盖 3 个步骤、1 条运行汇总、2 次越权拒绝、4 次复核动作与 2 次执行开始", len(audit.records) == 12),
    ]
    for label, ok in checks:
        print(("[ok] " if ok else "[fail] ") + label)
    if not all(ok for _, ok in checks):
        return 1
    print("demo_ok time=" + utc_now())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
