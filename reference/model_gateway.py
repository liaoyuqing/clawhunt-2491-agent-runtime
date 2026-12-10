"""模型接入配置：私有部署或境内合规网关。

地址与密钥只从环境变量读取，不写配置文件、不落库、不进日志；
日志与审计只允许输出掩码后的布尔存在性，不输出密钥本身。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

ENV_BASE_URL = "MODEL_GATEWAY_BASE_URL"
ENV_API_KEY = "MODEL_GATEWAY_API_KEY"
ENV_MODEL_ID = "MODEL_ID"
ENV_ALLOW_PLAINTEXT = "MODEL_GATEWAY_ALLOW_PLAINTEXT"
MASKED = "***"


class GatewayConfigError(ValueError):
    pass


@dataclass(frozen=True)
class GatewayConfig:
    base_url: str
    model_id: str = field(repr=False)
    api_key: str = field(repr=False)

    def __repr__(self) -> str:
        return (
            "GatewayConfig(base_url=" + repr(self.base_url)
            + ", model_id=" + repr(self.model_id)
            + ", api_key=" + repr(MASKED) + ")"
        )

    def describe(self) -> dict[str, object]:
        """日志/健康检查可安全输出的字段，永不包含密钥实体。"""

        return {
            "base_url": self.base_url,
            "model_id": self.model_id,
            "api_key_present": bool(self.api_key),
            "api_key_masked": MASKED,
        }


def load(env: Mapping[str, str] | None = None) -> GatewayConfig:
    source = os.environ if env is None else env
    missing = [name for name in (ENV_BASE_URL, ENV_API_KEY, ENV_MODEL_ID) if not source.get(name)]
    if missing:
        raise GatewayConfigError("缺少环境变量: " + ",".join(missing))
    base_url = source[ENV_BASE_URL].strip().rstrip("/")
    if not (base_url.startswith("https://") or base_url.startswith("http://")):
        raise GatewayConfigError("网关地址必须是 http(s) 绝对地址")
    if base_url.startswith("http://") and source.get(ENV_ALLOW_PLAINTEXT) != "1":
        raise GatewayConfigError("非 https 地址需显式设置 " + ENV_ALLOW_PLAINTEXT + "=1")
    return GatewayConfig(base_url=base_url, model_id=source[ENV_MODEL_ID].strip(), api_key=source[ENV_API_KEY].strip())


def health(env: Mapping[str, str] | None = None) -> dict[str, object]:
    """不抛异常的探活结果，用于启动自检与状态页。"""

    try:
        return {"ok": True, "config": load(env).describe()}
    except GatewayConfigError as exc:
        return {"ok": False, "error": str(exc)}

