"""复现清单校验器：把 README 的清单当作唯一事实源，逐项核对仓库产物。

只依赖标准库。用法（仓库根目录）：

    python scripts/verify_artifacts.py

校验五件事：
1. 清单里的每个文件都存在，字节数与 sha256（前 16 位）与清单一致；
2. 仓库里没有清单之外的受控文件（README 自身不列入，避免自引用）；
3. 三张 PNG 的 IHDR 宽高与清单一致，三份 Mermaid 源文件都在；
4. 三份文档的关键锚点仍在：架构六部分、分级五道闸门与拒绝矩阵、审计 25 字段表。
5. 图产物校验全程不依赖 Playwright：只读 PNG 头部与清单里的字节/哈希，末行标注
   diagrams_mode=prebuilt，表示校验的是仓库内已提交的预置图（不重新渲染）；
6. PNG 内嵌的 tEXt 块 SourceSHA256 必须等于同名 .mmd 源文件字节的 sha256（复用
   scripts/verify_diagram_sources.py 的块解析与 CRC 校验），末行 bound=3 为绑定通过数。

任何一项不一致都只打印第一处差异，退出码非 0。全部通过时末行为：

    RESULT: PASS files=<n> controlled=<n> png=3 mmd=3 bound=3 hashes=<n> docs=3 diagrams_mode=prebuilt

其中 files 是入库文件总数，controlled 是清单逐项列出的受控文件数；两者关系固定为
files = controlled + 1（README.md 自身不列入清单，避免自引用），测试会断言这个口径。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_diagram_sources import DiagramSourceError, verify_diagrams  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
MANIFEST_HEADING = "## 复现清单"

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules", "dist", ".mypy_cache"}
SKIP_FILES = {"README.md"}

ARCHITECTURE = "docs/agent-runtime-architecture.md"
GRADING = "docs/tool-grading.md"
AUDIT_DOC = "docs/audit-fields.md"

REQUIRED_PARTS = (
    "## 1. Agent 定义",
    "## 2. 工具注册表与分级",
    "## 3. 权限继承与最小权限",
    "## 4. 金额规则",
    "## 5. 审计字段",
    "## 6. 模型接入",
)
GATE_MARKS = ("①", "②", "③", "④", "⑤")
AUDIT_FIELD_COUNT = 25
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# 只读 PNG 头部与清单比对即可确认产物，不导入 Playwright；末行如实标注走预置图路径。
DIAGRAMS_MODE = "prebuilt"


class Mismatch(Exception):
    """第一处不一致。消息里只写相对路径与具体差值，便于直接定位。"""


def sha16(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    if not data.startswith(PNG_SIGNATURE) or len(data) < 24:
        raise Mismatch("不是合法 PNG: " + path.as_posix())
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def parse_manifest(text: str) -> list[tuple[str, int, str, str, str]]:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip() == MANIFEST_HEADING:
            start = index + 1
            break
    if start is None:
        raise Mismatch("README 缺少小节: " + MANIFEST_HEADING)
    rows: list[tuple[str, int, str, str, str]] = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("#"):
            break
        if not stripped.startswith("| `"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 5:
            raise Mismatch("清单行列数不是 5: " + stripped[:60])
        rel = cells[0].strip("`")
        if not cells[1].isdigit():
            raise Mismatch("清单行字节数不是整数: " + rel)
        rows.append((rel, int(cells[1]), cells[2], cells[3].strip("`"), cells[4]))
    if not rows:
        raise Mismatch("清单为空: " + MANIFEST_HEADING)
    return rows


def walk_controlled_files() -> list[str]:
    found: list[str] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if rel.as_posix() in SKIP_FILES:
            continue
        found.append(rel.as_posix())
    return found


def parse_field_rows(text: str) -> int:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip().startswith("| 字段名 |"):
            start = index + 2
            break
    if start is None:
        raise Mismatch(AUDIT_DOC + " 缺少字段表表头「| 字段名 |」")
    count = 0
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            break
        count += 1
    return count


def check_docs() -> int:
    architecture = (ROOT / ARCHITECTURE).read_text(encoding="utf-8")
    for heading in REQUIRED_PARTS:
        if heading not in architecture:
            raise Mismatch(ARCHITECTURE + " 缺少章节: " + heading)

    grading = (ROOT / GRADING).read_text(encoding="utf-8")
    for token in ("五道闸门", "拒绝行为矩阵"):
        if token not in grading:
            raise Mismatch(GRADING + " 缺少锚点: " + token)
    for mark in GATE_MARKS:
        if "| " + mark not in grading:
            raise Mismatch(GRADING + " 缺少第 " + mark + " 道闸门表格行")

    audit = (ROOT / AUDIT_DOC).read_text(encoding="utf-8")
    count = parse_field_rows(audit)
    if count != AUDIT_FIELD_COUNT:
        raise Mismatch(AUDIT_DOC + " 字段表行数 " + str(count) + " != " + str(AUDIT_FIELD_COUNT))
    return 3


def verify() -> tuple[int, int, int, int, int, int]:
    rows = parse_manifest(README.read_text(encoding="utf-8"))
    seen: set[str] = set()
    for rel, size, dims, digest, _desc in rows:
        if rel in seen:
            raise Mismatch("清单重复行: " + rel)
        seen.add(rel)
        path = ROOT / rel
        if not path.is_file():
            raise Mismatch("清单文件不存在: " + rel)
        actual_size = path.stat().st_size
        if actual_size != size:
            raise Mismatch(rel + " 字节数 " + str(actual_size) + " != 清单 " + str(size))
        actual_hash = sha16(path)
        if digest and digest != "—" and actual_hash != digest:
            raise Mismatch(rel + " sha256 前 16 位 " + actual_hash + " != 清单 " + digest)
        if dims and dims != "—":
            width, height = png_size(path)
            if dims != str(width) + "×" + str(height):
                raise Mismatch(rel + " 尺寸 " + str(width) + "×" + str(height) + " != 清单 " + dims)

    for rel in walk_controlled_files():
        if rel not in seen:
            raise Mismatch("仓库存在清单外文件: " + rel)

    pngs = [rel for rel, _s, dims, _h, _d in rows if rel.endswith(".png")]
    mmds = [rel for rel in seen if rel.endswith(".mmd")]
    if len(pngs) != 3:
        raise Mismatch("清单 PNG 数量 " + str(len(pngs)) + " != 3")
    if len(mmds) != 3:
        raise Mismatch("清单 Mermaid 源文件数量 " + str(len(mmds)) + " != 3")
    for rel in pngs:
        png_size(ROOT / rel)

    docs = check_docs()
    bound = verify_diagrams()
    hashes = sum(1 for _r, _s, _d, digest, _x in rows if digest and digest != "—")
    return len(rows), len(pngs), len(mmds), docs, hashes, bound


def main() -> int:
    try:
        controlled, pngs, mmds, docs, hashes, bound = verify()
    except (Mismatch, DiagramSourceError) as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        return 1
    files = controlled + 1  # README.md 自身不列入清单，避免自引用
    print("RESULT: PASS files=" + str(files) + " controlled=" + str(controlled)
          + " png=" + str(pngs) + " mmd=" + str(mmds) + " bound=" + str(bound)
          + " hashes=" + str(hashes) + " docs=" + str(docs)
          + " diagrams_mode=" + DIAGRAMS_MODE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
