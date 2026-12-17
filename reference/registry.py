"""工具注册表：集中登记、注册期强校验、运行时只认已登记工具。

关键约束：dispatch_mode 与 side_effect 必须匹配。external_send 只能声明
REVIEW_ONLY；把外发工具写成 AUTO 会在注册期被拒绝，不允许带病上线。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .models import DispatchMode, SideEffect, ToolSpec

Handler = Callable[[Mapping[str, Any], Any], Any]

REQUIRED_DISPATCH = {
    SideEffect.READ_ONLY: DispatchMode.AUTO,
    SideEffect.DRAFT_WRITE: DispatchMode.DRAFT_ONLY,
    SideEffect.EXTERNAL_SEND: DispatchMode.REVIEW_ONLY,
}


class RegistrationError(ValueError):
    """注册期拒绝。错误信息直接进启动日志，不带任何业务数据。"""


class UnknownTool(KeyError):
    def __init__(self, tool_name: str) -> None:
        super().__init__(tool_name)
        self.tool_name = tool_name


class DirectExecutionForbidden(RuntimeError):
    """external_send 绕过复核队列直接调用时抛出，属于代码缺陷而非业务拒绝。"""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, tuple[ToolSpec, Handler]] = {}

    def register(self, spec: ToolSpec, handler: Handler) -> None:
        if not callable(handler):
            raise RegistrationError("handler 不可调用: " + spec.tool_name)
        if spec.tool_name in self._tools:
            raise RegistrationError("工具重复登记: " + spec.tool_name)
        expected = REQUIRED_DISPATCH[spec.side_effect]
        if spec.dispatch_mode is not expected:
            raise RegistrationError(
                "执行路径与副作用等级不匹配: " + spec.tool_name
                + " side_effect=" + spec.side_effect.value
                + " dispatch_mode=" + spec.dispatch_mode.value
                + " 期望=" + expected.value
            )
        self._tools[spec.tool_name] = (spec, handler)

    def get(self, tool_name: str) -> ToolSpec:
        if tool_name not in self._tools:
            raise UnknownTool(tool_name)
        return self._tools[tool_name][0]

    def handler(self, tool_name: str) -> Handler:
        if tool_name not in self._tools:
            raise UnknownTool(tool_name)
        return self._tools[tool_name][1]

    def invoke(self, tool_name: str, payload: Mapping[str, Any], context: Any) -> Any:
        """唯一的调用入口。外发工具在这里被硬拦，队列是唯一出口。"""

        spec = self.get(tool_name)
        if spec.side_effect is SideEffect.EXTERNAL_SEND:
            raise DirectExecutionForbidden("external_send 不允许直接执行: " + tool_name)
        return self.handler(tool_name)(payload, context)

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def __len__(self) -> int:
        return len(self._tools)
