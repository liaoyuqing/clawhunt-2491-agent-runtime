"""给 diagrams/*.png 写入 SourceSHA256 tEXt 块，绑定同名 .mmd 源文件。

只依赖标准库；可重复执行（先删旧的 SourceSHA256 块再插入，不会产生重复块）。
按照 PNG 规范把 tEXt 块插在 IEND 之前，所有原有 chunk（含 IDAT）按字节原样保留，
因此不会重新编码或改变任何一个像素。用法（仓库根目录）：

    python scripts/stamp_diagram_sources.py
"""

from __future__ import annotations

import hashlib
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIAGRAMS = ROOT / "diagrams"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SOURCE_KEY = b"SourceSHA256"


class StampError(ValueError):
    pass


def make_chunk(ctype: bytes, payload: bytes) -> bytes:
    return (len(payload).to_bytes(4, "big") + ctype + payload
            + (zlib.crc32(ctype + payload) & 0xFFFFFFFF).to_bytes(4, "big"))


def stamp_png(data: bytes, source_sha256: str) -> bytes:
    """返回插入/替换 SourceSHA256 后的 PNG 字节；其余 chunk 原样保留。"""

    if not data.startswith(PNG_SIGNATURE):
        raise StampError("缺少 PNG 8 字节签名")
    out = [PNG_SIGNATURE]
    pos = len(PNG_SIGNATURE)
    inserted = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise StampError("chunk 头被截断")
        length = int.from_bytes(data[pos:pos + 4], "big")
        ctype = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise StampError("chunk 数据被截断")
        payload = data[pos + 8:pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length:end], "big")
        if zlib.crc32(ctype + payload) & 0xFFFFFFFF != crc:
            raise StampError("chunk CRC 不匹配: " + ctype.decode("latin-1"))
        if ctype == b"tEXt" and payload.startswith(SOURCE_KEY + b"\x00"):
            pos = end
            continue
        if ctype == b"IEND" and not inserted:
            out.append(make_chunk(b"tEXt", SOURCE_KEY + b"\x00" + source_sha256.encode("ascii")))
            inserted = True
        out.append(data[pos:end])
        pos = end
    if not inserted:
        raise StampError("未找到 IEND")
    return b"".join(out)


def main() -> int:
    sources = sorted(DIAGRAMS.glob("*.mmd"))
    if not sources:
        print("FAIL: 未找到任何 .mmd 源文件", file=sys.stderr)
        return 1
    for source in sources:
        image = source.with_suffix(".png")
        if not image.is_file():
            print("FAIL: 缺少渲染图 " + image.name, file=sys.stderr)
            return 1
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        stamped = stamp_png(image.read_bytes(), digest)
        image.write_bytes(stamped)
        print(source.name + " -> " + image.name + " bytes=" + str(len(stamped))
              + " source_sha256=" + digest[:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
