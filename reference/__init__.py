"""Agent 运行时参考骨架（纯标准库）。

文档见 docs/agent-runtime-architecture.md。本包只演示三条硬规则：
read_only 自动执行、draft_write 只落草稿并进复核队列、external_send 永不自动执行。
"""

__all__ = [
    "models",
    "permissions",
    "registry",
    "audit",
    "money",
    "queue",
    "executor",
    "model_gateway",
]
