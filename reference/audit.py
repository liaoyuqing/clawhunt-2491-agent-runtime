"""审计写入：字段顺序固定、摘要脱敏、逐行 JSON。

字段清单与 docs/audit-fields.md 一一对应，字段名不允许漂移；
新增字段必须先改文档、再改这里的 AUDIT_FIELDS，由测试守护一致性。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

SCHEMA_VERSION = "1.0"
MAX_SUMMARY_CHARS = 200
TRUNCATED = "...(truncated)"

AUDIT_FIELDS = (
    "schema_version",
    "run_id",
    "step_index",
    "agent_id",
    "tool_name",
    "side_effect",
    "dispatch_mode",
    "actor_id",
    "org_id",
    "site_id",
    "permission_point",
    "input_digest",
    "input_summary",
    "output_digest",
    "output_summary",
    "status",
    "deny_code",
    "queue_id",
    "approver_id",
    "tokens_in",
    "tokens_out",
    "duration_ms",
    "started_at",
    "ended_at",
    "model_alias",
)

REQUIRED_FIELDS = (
    "schema_version",
    "run_id",
    "step_index",
    "agent_id",
    "tool_name",
    "actor_id",
    "org_id",
    "status",
    "started_at",
    "ended_at",
)

_SECRET_KEY_RE = re.compile(r"(api[_-]?key|secret|password|authorization|cookie|token)", re.IGNORECASE)
REDACTED = "[redacted]"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _looks_like_secret(value: str) -> bool:
    """长、无空格、字母数字混合的串按凭据处理；宁可多脱敏，不漏写。"""

    if len(value) < 24 or any(ch.isspace() for ch in value):
        return False
    has_alpha = any(ch.isalpha() for ch in value)
    has_digit = any(ch.isdigit() for ch in value)
    return has_alpha and has_digit


def redact(value: Any) -> Any:
    """按字段名与形态双重脱敏：密钥、令牌、口令不进入摘要与日志。"""

    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if _SECRET_KEY_RE.search(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str) and _looks_like_secret(value):
        return REDACTED
    return value


def digest(value: Any) -> str:
    """摘要格式：sha256 前 16 位 + 原始字节数，便于对账又不回放内容。"""

    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()[:16] + ":" + str(len(raw))


def summarise(value: Any, limit: int = MAX_SUMMARY_CHARS) -> str:
    if value is None:
        return ""
    safe = redact(value)
    if isinstance(safe, str):
        text = safe
    else:
        text = json.dumps(safe, ensure_ascii=False, sort_keys=True, default=str)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - len(TRUNCATED)] + TRUNCATED


def build_record(**fields: Any) -> dict[str, Any]:
    """按 AUDIT_FIELDS 的顺序固化成一条记录；缺必填字段直接拒绝。"""

    fields.setdefault("schema_version", SCHEMA_VERSION)
    missing = [name for name in REQUIRED_FIELDS if fields.get(name) in (None, "")]
    if missing:
        raise ValueError("审计记录缺必填字段: " + ",".join(missing))
    return {name: fields.get(name) for name in AUDIT_FIELDS}


class AuditLog:
    """内存 + 可选 JSONL 双写。写入失败向上抛，不允许"审计丢失但业务继续"。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.records: list[dict[str, Any]] = []
        self._path = Path(path) if path is not None else None
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: Mapping[str, Any]) -> dict[str, Any]:
        ordered = build_record(**dict(record))
        line = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))
        if self._path is not None:
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        self.records.append(ordered)
        return ordered

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in self.records)

    def by_run(self, run_id: str) -> list[dict[str, Any]]:
        return [item for item in self.records if item["run_id"] == run_id]

