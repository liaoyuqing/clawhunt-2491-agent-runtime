"""测试夹具：三个等级的工具、发起人与复核人、内存审计。"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from reference.audit import AuditLog  # noqa: E402
from reference.executor import AgentRuntime  # noqa: E402
from reference.models import (  # noqa: E402
    AgentSpec,
    DispatchMode,
    Principal,
    SideEffect,
    StepRequest,
    ToolSpec,
)
from reference.queue import ReviewQueue  # noqa: E402
from reference.registry import ToolRegistry  # noqa: E402

ORG = "org-test-001"
SITE = "site-test-a"
SITE_B = "site-test-b"
SITES = frozenset({SITE})
TOOLS = ("data.read", "draft.create", "mail.send", "data.boom")
INITIATOR_POINTS = frozenset({"data.read", "draft.write", "mail.send"})
REVIEWER_POINTS = frozenset({"draft.write.approve", "mail.send.approve"})


class Env:
    """一套完整依赖；每个用例新建，避免队列与审计互相污染。"""

    def __init__(self, agent_kwargs: dict | None = None) -> None:
        self.calls = {"read": 0, "draft": 0, "send": 0, "boom": 0}
        self.drafts: list[dict] = []
        self.published: list[dict] = []
        self.audit = AuditLog()
        self.registry = ToolRegistry()
        self._register_tools()
        self.queue = ReviewQueue(self.registry, self.audit)
        self.runtime = AgentRuntime(self.registry, self.audit, self.queue)
        kwargs = {
            "agent_id": "test-agent",
            "purpose": "单元测试",
            "org_id": ORG,
            "model_alias": "test-model",
            "tools": TOOLS,
            "permission_points": INITIATOR_POINTS,
            "allowed_sites": (SITE,),
        }
        kwargs.update(agent_kwargs or {})
        self.agent = AgentSpec(**kwargs)
        self.principal = Principal("user-init-1", ORG, SITE, INITIATOR_POINTS, SITES)
        self.reviewer = Principal("user-review-1", ORG, SITE, REVIEWER_POINTS, SITES)

    def _register_tools(self) -> None:
        def read_handler(payload, context):
            self.calls["read"] += 1
            return {"id": payload.get("id", "ACC-1"), "ok": True}

        def draft_handler(payload, context):
            self.calls["draft"] += 1
            draft = {"payload": dict(payload), "draft": True, "published": context.publish}
            if context.publish:
                self.published.append(draft)
            else:
                context.drafts.append(draft)
                self.drafts.append(draft)
            return draft

        def send_handler(payload, context):
            self.calls["send"] += 1
            return {"sent": True, "group": payload.get("group", "g-1")}

        def boom_handler(payload, context):
            self.calls["boom"] += 1
            raise RuntimeError("boom")

        self.registry.register(
            ToolSpec(
                tool_name="data.read",
                side_effect=SideEffect.READ_ONLY,
                dispatch_mode=DispatchMode.AUTO,
                permission_point="data.read",
                input_schema={"type": "object", "properties": {"id": {"type": "string"}}},
            ),
            read_handler,
        )
        self.registry.register(
            ToolSpec(
                tool_name="draft.create",
                side_effect=SideEffect.DRAFT_WRITE,
                dispatch_mode=DispatchMode.DRAFT_ONLY,
                permission_point="draft.write",
                input_schema={"type": "object", "properties": {"amount": {"type": "integer"}}},
            ),
            draft_handler,
        )
        self.registry.register(
            ToolSpec(
                tool_name="mail.send",
                side_effect=SideEffect.EXTERNAL_SEND,
                dispatch_mode=DispatchMode.REVIEW_ONLY,
                permission_point="mail.send",
                input_schema={"type": "object", "properties": {"group": {"type": "string"}}},
            ),
            send_handler,
        )
        self.registry.register(
            ToolSpec(
                tool_name="data.boom",
                side_effect=SideEffect.READ_ONLY,
                dispatch_mode=DispatchMode.AUTO,
                permission_point="data.read",
                input_schema={"type": "object", "properties": {}},
            ),
            boom_handler,
        )

    def run(self, *steps, agent=None, principal=None):
        return self.runtime.run(agent or self.agent, principal or self.principal, list(steps))

    def step(self, tool_name, **payload):
        return StepRequest(tool_name, payload)


def read_step(**payload) -> StepRequest:
    return StepRequest("data.read", payload)


def draft_step(**payload) -> StepRequest:
    return StepRequest("draft.create", payload)


def send_step(**payload) -> StepRequest:
    return StepRequest("mail.send", payload)
