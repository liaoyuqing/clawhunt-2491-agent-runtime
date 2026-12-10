"""权限继承与最小权限收敛。

规则：有效权限 = 发起人权限点 ∩ Agent 声明权限点；再叠加 org_id 绑定与
site_id 作用域。任何一项不满足都 fail-closed，由运行时写 denied 审计。
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import AgentSpec, Principal, ToolSpec


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: str = ""
    detail: str = ""

    @classmethod
    def allow(cls) -> "Decision":
        return cls(True)

    @classmethod
    def deny(cls, code: str, detail: str = "") -> "Decision":
        return cls(False, code, detail)


def effective_permission_points(agent: AgentSpec, principal: Principal) -> frozenset[str]:
    """两侧都声明过的权限点才生效，任何一侧缺失都不继承。"""

    return frozenset(principal.permission_points).intersection(agent.permission_points)


def check(agent: AgentSpec, principal: Principal, tool: ToolSpec) -> Decision:
    """按「先声明、再作用域、后权限点」的顺序校验，顺序固定便于审计复现。"""

    if tool.name not in agent.tools:
        return Decision.deny("tool_not_declared", tool.name)
    if principal.org_id != agent.org_id:
        return Decision.deny("org_out_of_scope", principal.org_id)
    if agent.allowed_sites and principal.site_id not in agent.allowed_sites:
        return Decision.deny("site_out_of_scope", str(principal.site_id))
    if tool.permission_point not in effective_permission_points(agent, principal):
        return Decision.deny("permission_missing", tool.permission_point)
    return Decision.allow()

