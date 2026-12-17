"""运行时的数据结构与不变量。

本模块只放数据定义，不执行任何副作用。所有校验失败都抛 ValueError 子类，
由运行时转换成审计里的 denied 记录，不允许静默忽略或降级。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Tuple

DEFAULT_MAX_STEPS = 10
DEFAULT_RUN_TIMEOUT_S = 120.0
DEFAULT_TOKEN_BUDGET = 20000
MAX_STEPS_LIMIT = 50
MAX_RUN_TIMEOUT_S = 600.0
MAX_TOKEN_BUDGET = 200000

_AGENT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{2,47}$")
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+){1,2}$")
_PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+){1,3}$")


class SideEffect(str, Enum):
    """工具副作用等级。等级在注册期确定，调用方不能在运行时改写。"""

    READ_ONLY = "read_only"
    DRAFT_WRITE = "draft_write"
    EXTERNAL_SEND = "external_send"


class DispatchMode(str, Enum):
    """执行路径声明。必须与副作用等级匹配，注册期强校验。"""

    AUTO = "auto"
    DRAFT_ONLY = "draft_only"
    REVIEW_ONLY = "review_only"


class StepStatus(str, Enum):
    SUCCESS = "success"
    QUEUED = "queued"
    DENIED = "denied"
    FAILED = "failed"


class QueueStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    EXECUTING = "executing"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


@dataclass(frozen=True)
class Principal:
    """发起人身份。权限点与授权站点由上游身份服务下发，本模块只做求交与作用域校验。

    `site_id` 是本次请求的目标站点，`allowed_sites` 是该主体被 IAM 授权的站点集合。
    两者都不参与「补全」：Agent 侧授权只作为上限，必须与这里求交，空集即全部拒绝。
    """

    actor_id: str
    org_id: str
    site_id: str | None = None
    permission_points: frozenset[str] = frozenset()
    allowed_sites: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.actor_id or not self.org_id:
            raise ValueError("actor_id 与 org_id 不能为空")
        if self.site_id is not None and not self.site_id.strip():
            raise ValueError("site_id 不能为空串")
        for site in self.allowed_sites:
            if not site.strip():
                raise ValueError("allowed_sites 不能含空值")


@dataclass(frozen=True)
class ToolSpec:
    """工具注册表条目。tool_name 全局唯一，与审计字段同名；permission_point 是调用所需的最小权限点。"""

    tool_name: str
    side_effect: SideEffect
    dispatch_mode: DispatchMode
    permission_point: str
    input_schema: Mapping[str, Any]
    summary: str = ""

    def __post_init__(self) -> None:
        if not _TOOL_NAME_RE.match(self.tool_name):
            raise ValueError("工具名不合法: " + repr(self.tool_name))
        if not isinstance(self.side_effect, SideEffect):
            raise ValueError("side_effect 必须是 SideEffect: " + repr(self.side_effect))
        if not isinstance(self.dispatch_mode, DispatchMode):
            raise ValueError("dispatch_mode 必须是 DispatchMode: " + repr(self.dispatch_mode))
        if not _PERMISSION_RE.match(self.permission_point):
            raise ValueError("权限点不合法: " + repr(self.permission_point))
        if not isinstance(self.input_schema, Mapping):
            raise ValueError("input_schema 必须是映射")
        if self.input_schema.get("type") != "object":
            raise ValueError("input_schema.type 必须是 object")


@dataclass(frozen=True)
class AgentSpec:
    """Agent 定义。默认值即平台默认：10 步、120 秒、2 万 token。"""

    agent_id: str
    purpose: str
    org_id: str
    model_alias: str
    tools: Tuple[str, ...]
    permission_points: frozenset[str] = frozenset()
    allowed_sites: Tuple[str, ...] = ()
    max_steps: int = DEFAULT_MAX_STEPS
    run_timeout_s: float = DEFAULT_RUN_TIMEOUT_S
    token_budget: int = DEFAULT_TOKEN_BUDGET

    def __post_init__(self) -> None:
        if not _AGENT_ID_RE.match(self.agent_id):
            raise ValueError("agent_id 不合法: " + repr(self.agent_id))
        if not self.purpose.strip():
            raise ValueError("purpose 不能为空")
        if not self.org_id.strip():
            raise ValueError("org_id 不能为空")
        if not self.model_alias.strip():
            raise ValueError("model_alias 不能为空")
        if not self.tools:
            raise ValueError("tools 至少声明一个工具")
        for name in self.tools:
            if not _TOOL_NAME_RE.match(name):
                raise ValueError("工具名不合法: " + repr(name))
        for point in self.permission_points:
            if not _PERMISSION_RE.match(point):
                raise ValueError("权限点不合法: " + repr(point))
        for site in self.allowed_sites:
            if not site.strip():
                raise ValueError("allowed_sites 不能含空值")
        if self.max_steps < 1 or self.max_steps > MAX_STEPS_LIMIT:
            raise ValueError("max_steps 超出范围 1.." + str(MAX_STEPS_LIMIT))
        if not 1.0 <= float(self.run_timeout_s) <= MAX_RUN_TIMEOUT_S:
            raise ValueError("run_timeout_s 超出范围 1..600")
        if self.token_budget < 1 or self.token_budget > MAX_TOKEN_BUDGET:
            raise ValueError("token_budget 超出范围 1.." + str(MAX_TOKEN_BUDGET))


@dataclass(frozen=True)
class StepRequest:
    """计划中的一步。payload 是模型给出的结构化参数，运行前不信任其内容。"""

    tool_name: str
    payload: Mapping[str, Any]
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class ExecutionContext:
    """传给工具实现的只读上下文。publish=False 时只允许写草稿。"""

    run_id: str
    step_index: int
    agent_id: str
    publish: bool = False
    queue_id: str | None = None
    drafts: list[dict] = field(default_factory=list)


@dataclass
class RunReport:
    """一次运行的终态摘要，用于上层接口返回与测试断言。"""

    run_id: str
    status: str
    steps: list[dict]
    queue_ids: list[str]
    audit_count: int = 0
    deny_code: str | None = None
