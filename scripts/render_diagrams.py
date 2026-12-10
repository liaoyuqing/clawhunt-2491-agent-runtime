"""把 diagrams/ 下的 Mermaid 时序图渲染为 PNG。

这是文档配图工具，不参与运行时与测试，也不被任何测试导入。依赖：

    pip install playwright==1.64.1
    playwright install chromium
    npm install mermaid@11.12.0

用法（仓库根目录）：

    python scripts/render_diagrams.py --mermaid-js node_modules/mermaid/dist/mermaid.min.js

输出：与源文件同名的 PNG，宽 1400 像素，白底，便于评审直接查看。
"""

import argparse
import hashlib
import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stamp_diagram_sources import stamp_png  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

WIDTH = 1400
MIN_HEIGHT = 620


def build_page(source: str) -> str:
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        'body{margin:0;background:#fff;}'
        f'#canvas{{display:inline-block;width:fit-content;min-width:{WIDTH}px;'
        f'min-height:{MIN_HEIGHT}px;padding:24px;'
        'box-sizing:border-box;background:#fff;'
        'font-family:"Segoe UI","Microsoft YaHei",sans-serif;}'
        '</style></head><body>'
        f'<div id="canvas"><pre class="mermaid">{html.escape(source)}</pre></div>'
        '</body></html>'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Render Mermaid diagrams to PNG")
    parser.add_argument(
        "--mermaid-js",
        default="node_modules/mermaid/dist/mermaid.min.js",
        help="mermaid 打包文件路径（默认取仓库内 node_modules）",
    )
    parser.add_argument("--only", default=None, help="只渲染指定名字（不含扩展名）")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    bundle = Path(args.mermaid_js).resolve()
    if not bundle.is_file():
        print("找不到 mermaid 打包文件: " + str(bundle), file=sys.stderr)
        return 2

    diagrams = root / "diagrams"
    sources = sorted(diagrams.glob("*.mmd"))
    if args.only:
        sources = [p for p in sources if p.stem == args.only]
    if not sources:
        print("没有可渲染的 .mmd 源文件", file=sys.stderr)
        return 2

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH + 800, "height": 1000})
        for src in sources:
            page.set_content(build_page(src.read_text(encoding="utf-8")), wait_until="load")
            page.add_script_tag(path=str(bundle))
            page.evaluate(
                "() => mermaid.initialize({startOnLoad:false,theme:'default',"
                "securityLevel:'loose',sequence:{useMaxWidth:false,mirrorActors:false}})"
            )
            page.evaluate("() => mermaid.run({querySelector:'.mermaid'})")
            page.wait_for_selector("#canvas svg", timeout=30000)
            page.wait_for_timeout(400)
            target = diagrams / (src.stem + ".png")
            page.locator("#canvas").screenshot(path=str(target))
            digest = hashlib.sha256(src.read_bytes()).hexdigest()
            target.write_bytes(stamp_png(target.read_bytes(), digest))
            print("已渲染并绑定源哈希 " + target.name)
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
