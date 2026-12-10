"""AC3/AC4 与文档一致性：章节、对比维度、审计字段表、时序图产物。"""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reference.audit import AUDIT_FIELDS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
DIAGRAMS = ROOT / "diagrams"

ARCHITECTURE = DOCS / "agent-runtime-architecture.md"
GRADING = DOCS / "tool-grading.md"
AUDIT_DOC = DOCS / "audit-fields.md"

DIAGRAM_NAMES = (
    "01-readonly-query",
    "02-draft-review-queue",
    "03-external-send-blocked",
)


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("不是 PNG: " + path.name)
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def parse_field_table(text: str) -> list[str]:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip().startswith("| 字段名 |"):
            start = index + 2
            break
    if start is None:
        raise AssertionError("找不到审计字段表头")
    names = []
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        names.append(cells[0].strip("`"))
    return names


class DocsTest(unittest.TestCase):
    def test_required_documents_exist(self):
        for path in (ARCHITECTURE, GRADING, AUDIT_DOC, ROOT / "README.md"):
            self.assertTrue(path.is_file(), str(path))

    def test_architecture_has_six_required_parts(self):
        text = ARCHITECTURE.read_text(encoding="utf-8")
        for heading in (
            "## 1. Agent 定义",
            "## 2. 工具注册表与分级",
            "## 3. 权限继承与最小权限",
            "## 4. 金额规则",
            "## 5. 审计字段",
            "## 6. 模型接入",
        ):
            self.assertIn(heading, text)

    def test_architecture_explains_external_send(self):
        text = ARCHITECTURE.read_text(encoding="utf-8")
        for token in ("external_send", "复核队列", "pending", "approved", "rejected", "executed"):
            self.assertIn(token, text)

    def test_comparison_covers_four_dimensions_and_recommendation(self):
        text = ARCHITECTURE.read_text(encoding="utf-8")
        for dim in ("私有化部署", "可审计性", "依赖体积", "学习成本"):
            self.assertIn(dim, text)
        self.assertIn("推荐", text)
        self.assertIn("不适用", text)

    def test_grading_doc_covers_three_levels_and_transitions(self):
        text = GRADING.read_text(encoding="utf-8")
        for token in ("read_only", "draft_write", "external_send"):
            self.assertIn(token, text)
        for token in ("pending", "approved", "rejected", "executed"):
            self.assertIn(token, text)
        self.assertIn("拒绝行为", text)

    def test_audit_doc_matches_code_fields(self):
        text = AUDIT_DOC.read_text(encoding="utf-8")
        self.assertEqual(tuple(parse_field_table(text)), AUDIT_FIELDS)

    def test_audit_doc_states_retention(self):
        text = AUDIT_DOC.read_text(encoding="utf-8")
        self.assertIn("保留期", text)
        self.assertIn("180 天", text)

    def test_three_diagram_sources_and_pngs_exist(self):
        for name in DIAGRAM_NAMES:
            source = DIAGRAMS / (name + ".mmd")
            image = DIAGRAMS / (name + ".png")
            self.assertTrue(source.is_file(), source.name)
            self.assertTrue(image.is_file(), image.name)
            self.assertIn("sequenceDiagram", source.read_text(encoding="utf-8"))

    def test_pngs_are_real_and_wide_enough(self):
        for name in DIAGRAM_NAMES:
            image = DIAGRAMS / (name + ".png")
            width, height = png_size(image)
            self.assertGreaterEqual(width, 1200, name)
            self.assertGreaterEqual(height, 500, name)
            self.assertGreater(image.stat().st_size, 20000, name)

    def test_architecture_links_all_diagrams(self):
        text = ARCHITECTURE.read_text(encoding="utf-8")
        for name in DIAGRAM_NAMES:
            self.assertIn("diagrams/" + name + ".png", text)
            self.assertIn("diagrams/" + name + ".mmd", text)

    def test_diagrams_doc_declares_render_toolchain(self):
        doc = DOCS / "diagrams.md"
        self.assertTrue(doc.is_file(), doc.name)
        text = doc.read_text(encoding="utf-8")
        for token in ("mermaid-cli", "playwright", "render_diagrams.py"):
            self.assertIn(token, text)
        self.assertIn("diagrams_mode=prebuilt", text)
        self.assertIn("docs/diagrams.md", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_optional_requirements_match_diagrams_doc(self):
        optional = ROOT / "requirements-optional.txt"
        self.assertTrue(optional.is_file(), optional.name)
        pins = [line.strip() for line in optional.read_text(encoding="utf-8").splitlines()
                if line.strip().startswith("playwright==")]
        self.assertEqual(len(pins), 1, "requirements-optional.txt 应恰好一行 playwright 钉版本")
        self.assertIn(pins[0], (DOCS / "diagrams.md").read_text(encoding="utf-8"))

    def test_readme_lists_reproduction_commands(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for command in (
            "python -m reference.demo",
            "python -m unittest discover -s tests -v",
            "python scripts/verify_artifacts.py",
        ):
            self.assertIn(command, text)

    def test_permission_semantics_are_documented(self):
        architecture = ARCHITECTURE.read_text(encoding="utf-8")
        grading = GRADING.read_text(encoding="utf-8")
        for token in ("SITE_NOT_ALLOWED", "ORG_MISMATCH", "Agent 只是权限上限"):
            self.assertIn(token, architecture)
        for token in ("SITE_NOT_ALLOWED", "ORG_MISMATCH", "五道闸门"):
            self.assertIn(token, grading)

    def test_docs_do_not_use_placeholder_markers(self):
        markers = ("TO" + "DO", "FIX" + "ME", "待" + "补充")
        for path in (ARCHITECTURE, GRADING, AUDIT_DOC):
            text = path.read_text(encoding="utf-8")
            for marker in markers:
                self.assertNotIn(marker, text, path.name)


if __name__ == "__main__":
    unittest.main()
