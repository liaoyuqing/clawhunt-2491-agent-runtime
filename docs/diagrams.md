# 时序图：预置产物与重生成工具链

本仓库随 AC3 提交 3 组时序图（Mermaid 源文件 + 渲染后的 PNG）。PNG 由 `scripts/render_diagrams.py`
驱动无头浏览器渲染，这条链路属于**可选开发工具链**：运行、测试与验收都不需要它。

## 结论

| 场景 | 需要安装 | 命令 |
| --- | --- | --- |
| 验收 / CI / 只核对图 | 无（零第三方依赖） | `python -m unittest discover -s tests`、`python scripts/verify_artifacts.py` |
| 改了 `.mmd` 后重生成 PNG | Node.js、mermaid、Playwright | 见「路径 B」 |

`python scripts/verify_artifacts.py` 的末行带 `diagrams_mode=prebuilt`，表示本轮校验的是仓库内已提交的
PNG：只读取 IHDR 宽高、字节数与 sha256，不启动浏览器、不导入 Playwright。

## 提交的 3 张图（路径 A：直接用预置图）

| 场景 | 源文件 | PNG | 尺寸 | 字节 | sha256 前 16 位 |
| --- | --- | --- | --- | --- | --- |
| 只读查询直接执行 | `diagrams/01-readonly-query.mmd` | `diagrams/01-readonly-query.png` | 1589×761 | 40348 | `f2b6702ba6e38ccd` |
| 草稿进入复核队列后人工发布 | `diagrams/02-draft-review-queue.mmd` | `diagrams/02-draft-review-queue.png` | 2012×1236 | 68386 | `3722b649304a6330` |
| 外发被拦截、批准后仅执行一次 | `diagrams/03-external-send-blocked.mmd` | `diagrams/03-external-send-blocked.png` | 1524×1070 | 52102 | `8a60e6c13258944a` |

尺寸、字节数与 sha256 同时列在 README 的复现清单里，由 `scripts/verify_artifacts.py` 逐项核对；
`tests/test_docs.py` 另断言三份源文件存在、含 `sequenceDiagram`，且 PNG 至少 1200 像素宽、500 像素高、
大于 20 KB。验收只依赖这两条，不重新渲染。

## 路径 B：重生成（仅在修改 `.mmd` 后需要）

工具链版本（实测后钉死）：

| 组件 | 版本 | 作用 |
| --- | --- | --- |
| Node.js | 26.13.1（实测环境） | 安装 mermaid 包 |
| `@mermaid-js/mermaid-cli` | `11.12.0` | 提供 `mmdc` CLI，并与下一行同装以取得同一份 mermaid 包 |
| `mermaid` | `11.12.0` | **必须钉死**：脚本读取它的 `dist/mermaid.min.js`；只装 mermaid-cli 时其 `^11` 依赖会解析到更新版本（实测 11.17.2），渲染像素会变 |
| `playwright`（Python 包） | `playwright==1.64.1` | 见 `requirements-optional.txt`；实测可逐字节复现提交的 PNG |
| Chromium | 由 Playwright 安装 | 渲染内核，命令见下 |

命令（bash，仓库根目录）：

```bash
npm i -g @mermaid-js/mermaid-cli@11.12.0 mermaid@11.12.0
pip install -r requirements-optional.txt
python -m playwright install chromium
python scripts/render_diagrams.py --mermaid-js "$(npm root -g)/mermaid/dist/mermaid.min.js"
```

PowerShell 把最后一行换成 `--mermaid-js "$(npm root -g)\mermaid\dist\mermaid.min.js"`。
脚本会检查该文件存在，找不到时以退出码 2 结束；正常时逐图打印「已渲染 <文件名>」，并覆盖 `diagrams/` 下同名 PNG。

不需要 `mmdc` 预览时，可在第一条命令前加 `PUPPETEER_SKIP_DOWNLOAD=true`（PowerShell 为
`$env:PUPPETEER_SKIP_DOWNLOAD='true'`），跳过 mermaid-cli 自带的 Chrome 下载：本仓库脚本只用
`python -m playwright install chromium` 装的那份 Chromium。

实测记录（2026-12-11）：按上表版本重生成，三张 PNG 的字节数与 sha256 与提交版本完全一致
（40348/`f2b6702ba6e38ccd`、68386/`3722b649304a6330`、52102/`8a60e6c13258944a`），
重跑 `python scripts/verify_artifacts.py` 仍为 PASS。

注意：

- 渲染结果依赖 Chromium 版本。实测换用 Playwright 1.49.0 时三张图尺寸一致（1589×761 等），
  PNG 字节数不同（40348→42992 等）；因此本仓库把**能逐字节复现清单的 1.64.1** 写进 `requirements-optional.txt`。
  若换版本后重生成，`verify_artifacts` 会指出第一处字节或哈希差异，按新图更新 README 清单，或保留预置图。
- 也可以直接用 mermaid-cli 的 `mmdc` 预览：`mmdc -i diagrams/02-draft-review-queue.mmd -o preview.png -w 1400 -b white`。
  mmdc 的截取规则与 `render_diagrams.py` 不同（实测宽 1384、带更宽留白），只用于人工查看，不作为提交图来源。
- 本文件与 `requirements-optional.txt` 的版本必须一致，`tests/test_docs.py` 会断言这一点。

## CI 与验收不需要路径 B

仓库里已提交成品 PNG，任何评审环境裸跑 `python -m unittest discover -s tests` 与
`python scripts/verify_artifacts.py` 即可核对图是否存在、尺寸是否正确、字节与哈希是否匹配，
不需要 Node.js、mermaid、Playwright 或 Chromium。
