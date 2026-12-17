"""权限继承与最小权限收敛。

规则：有效权限点 = 发起人权限点 ∩ Agent 权限点；有效站点 = 发起人授权站点 ∩ Agent 授权站点。
Agent 只是权限上限，不是权限来源：两侧授权必须同时覆盖目标站点，任一侧为空即空集，
空集拒绝所有站点请求，绝不解释为「不限制」。任何一项不满足都 fail-closed，
由运行时写 denied 审计。
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import AgentSpec, Principal, ToolSpec

# 403 语义的稳定拒绝码：调用方只看码，不看内部集合。
DENY_ORG_MISMATCH = "ORG_MISMATCH"
DENY_SITE_NOT_ALLOWED = "SITE_NOT_ALLOWED"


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


@dataclass(frozen=True)
class ScopeGrant:
    """一次作用域判定的完整结果：交集、目标站点与结论，便于审计与测试断言。"""

    allowed_sites: frozenset[str]
    requested_site: str | None
    decision: Decision

    @property
    def allowed(self) -> bool:
        return self.decision.allowed


def effective_permission_points(agent: AgentSpec, principal: Principal) -> frozenset[str]:
    """两侧都声明过的权限点才生效，任何一侧缺失都不继承。"""

    return frozenset(principal.permission_points).intersection(agent.permission_points)


def effective_sites(agent: AgentSpec, principal: Principal) -> frozenset[str]:
    """两侧都授权过的站点才生效；任一侧为空就是空集，不补全、不放行。"""

    return frozenset(principal.allowed_sites).intersection(agent.allowed_sites)


def resolve_scope(
    principal: Principal,
    agent: AgentSpec,
    requested_site: str | None = None,
) -> ScopeGrant:
    """判定本次请求可用的站点集合，返回交集与结论（不抛异常，结论进审计）。

    顺序固定：先校验双 org 一致，再求站点交集，最后看目标站点是否落在交集内。
    交集为空与「请求站点不在交集」返回同一个拒绝码，避免调用方从差异里嗅探授权面。
    """

    if agent.org_id != principal.org_id:
        return ScopeGrant(
            allowed_sites=frozenset(),
            requested_site=requested_site,
            decision=Decision.deny(DENY_ORG_MISMATCH, agent.org_id),
        )
    allowed = effective_sites(agent, principal)
    if not allowed:
        # 任一侧 allowed_sites 为空都会走到这里：空集不是「不限制」，而是全部拒绝。
        return ScopeGrant(
            allowed_sites=allowed,
            requested_site=requested_site,
            decision=Decision.deny(DENY_SITE_NOT_ALLOWED, "empty_intersection"),
        )
    if requested_site is None or requested_site not in allowed:
        return ScopeGrant(
            allowed_sites=allowed,
            requested_site=requested_site,
            decision=Decision.deny(DENY_SITE_NOT_ALLOWED, str(requested_site)),
        )
    return ScopeGrant(allowed_sites=allowed, requested_site=requested_site, decision=Decision.allow())


def check(agent: AgentSpec, principal: Principal, tool: ToolSpec) -> Decision:
    """按「先声明、再作用域、后权限点」的顺序校验，顺序固定便于审计复现。"""

    if tool.tool_name not in agent.tools:
        return Decision.deny("tool_not_declared", tool.tool_name)
    grant = resolve_scope(principal, agent, principal.site_id)
    if not grant.allowed:
        return grant.decision
    if tool.permission_point not in effective_permission_points(agent, principal):
        return Decision.deny("permission_missing", tool.permission_point)
    return Decision.allow()
