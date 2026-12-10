"""离线校验 PNG 与 Mermaid 源文件的强绑定。

只依赖标准库。用法（仓库根目录）：

    python scripts/verify_diagram_sources.py

对每个 `diagrams/*.mmd`：计算源文件字节的 SHA-256，打开同名 PNG，逐块解析并校验
PNG 8 字节签名、每个 chunk 的长度边界与 CRC32，要求 PNG 以 IEND 结束，且恰好存在一个
`tEXt` 块，键名为 `SourceSHA256`，值为源文件 sha256 的小写十六进制。
任何缺失、重复、值不符、CRC 错误或文件损坏都以退出码 1 结束。全部通过时末行为：

    RESULT: PASS diagrams=3 bound=3 source_sha256_match=3
"""

from __future__ import annotations

import hashlib
import re
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIAGRAMS = ROOT / "diagrams"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SOURCE_KEY = b"SourceSHA256"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class DiagramSourceError(ValueError):
    """第一处不一致；消息里只写文件名与具体原因。"""


def iter_chunks(data: bytes):
    """按 PNG 规范切块并校验每个 chunk 的 CRC32，产出 (type, payload)。"""

    if not data.startswith(PNG_SIGNATURE):
        raise DiagramSourceError("缺少 PNG 8 字节签名")
    pos = len(PNG_SIGNATURE)
    while pos < len(data):
        if pos + 12 > len(data):
            raise DiagramSourceError("chunk 头被截断")
        length = int.from_bytes(data[pos:pos + 4], "big")
        ctype = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise DiagramSourceError("chunk 数据被截断")
        payload = data[pos + 8:pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length:end], "big")
        if zlib.crc32(ctype + payload) & 0xFFFFFFFF != crc:
            raise DiagramSourceError("chunk CRC 不匹配: " + ctype.decode("latin-1"))
        yield ctype, payload
        pos = end


def png_source_hash(path: Path) -> str:
    """读取 PNG 内的 SourceSHA256 文本值；不存在或不唯一都报错。"""

    found: str | None = None
    last = b""
    for ctype, payload in iter_chunks(path.read_bytes()):
        last = ctype
        if ctype == b"tEXt" and payload.startswith(SOURCE_KEY + b"\x00"):
            try:
                value = payload[len(SOURCE_KEY) + 1:].decode("ascii")
            except UnicodeDecodeError as exc:
                raise DiagramSourceError(path.name + " 的 tEXt 值不是 ASCII") from exc
            if found is not None:
                raise DiagramSourceError(path.name + " 含多个 SourceSHA256 块")
            found = value
    if last != b"IEND":
        raise DiagramSourceError(path.name + " 未以 IEND 结束")
    if found is None:
        raise DiagramSourceError(path.name + " 缺少 tEXt/源哈希块 SourceSHA256")
    if not HEX64.match(found):
        raise DiagramSourceError(path.name + " 的 SourceSHA256 不是 64 位小写十六进制")
    return found


def verify_diagrams(diagrams: Path = DIAGRAMS) -> int:
    """逐个绑定 .mmd 与 .png；返回校验通过的图数量。"""

    sources = sorted(diagrams.glob("*.mmd"))
    if not sources:
        raise DiagramSourceError("未找到任何 .mmd 源文件: " + diagrams.as_posix())
    for source in sources:
        image = source.with_suffix(".png")
        if not image.is_file():
            raise DiagramSourceError("缺少渲染图: " + image.as_posix())
        expected = hashlib.sha256(source.read_bytes()).hexdigest()
        actual = png_source_hash(image)
        if actual != expected:
            raise DiagramSourceError(
                image.name + " 内嵌源哈希与 " + source.name + " 不一致: " + actual + " != " + expected
            )
    return len(sources)


def main() -> int:
    try:
        count = verify_diagrams()
    except DiagramSourceError as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    print("RESULT: PASS diagrams=" + str(count) + " bound=" + str(count)
          + " source_sha256_match=" + str(count))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
