# Agent 运行时架构草案（S6-PLAN-012）

面向单组织私有化部署的 Agent 运行时设计草案，覆盖 Agent 定义、工具注册与分级、权限继承、金额引用、
审计留痕与模型接入六部分，并附一个只用 Python 标准库实现的可运行骨架，用来证明规则可实现、拒绝路径真实存在。

## 仓库结构

```text
docs/        三份设计文档（架构、工具分级、审计字段）
diagrams/    三张时序图：Mermaid 源文件 + 渲染后的 PNG
reference/   纯标准库运行时骨架与演示
tests/       unittest 用例
scripts/     文档配图渲染脚本（可选，不参与运行时与测试）
```

## 环境

- Python 3.11 及以上；运行时与测试只依赖标准库，无需安装第三方包；
- 无数据库、无消息队列、无外部服务依赖。

## 快速开始

在仓库根目录执行：

```bash
python -m reference.demo
```

演示会依次展示三类工具的三种行为：只读查询直接执行、草稿写入后进入复核队列、外发只入队且发送次数为 0；
并演示发起人自批被拒、缺少审批权限点被拒、草稿批准后发布、外发批准后仅执行一次，以及注册期拒绝
“外发工具声明为自动执行”的误配。最后打印审计 JSON Lines 与不变式自检结果，正常结束时末行为 `demo_ok`。

## 测试

```bash
python -m unittest discover -s tests -v
```

裸跑即可（不依赖任何环境变量），退出码为 0 表示全部通过；已安装 pytest 时也可用 `python -m pytest tests -q`。
若终端编码与 Python 默认编码不一致导致中文显示为问号，可先设置 `PYTHONIOENCODING=utf-8` 后再运行，不影响测试结果。

## 文档

| 文档 | 内容 |
| --- | --- |
| [`docs/agent-runtime-architecture.md`](docs/agent-runtime-architecture.md) | 六部分设计、两种实现方案对比与推荐 |
| [`docs/tool-grading.md`](docs/tool-grading.md) | 三档副作用等级、执行路径、拒绝行为、复核状态机 |
| [`docs/audit-fields.md`](docs/audit-fields.md) | 25 个审计字段、状态枚举、脱敏规则、保留期 |

建议按“架构 → 分级 → 审计”的顺序阅读；每份文档末尾都给出对应的代码位置与守护测试。

## 时序图

| 图 | 场景 | 源文件 | 渲染结果 |
| --- | --- | --- | --- |
| 01 | 只读查询直接执行 | `diagrams/01-readonly-query.mmd` | `diagrams/01-readonly-query.png` |
| 02 | 草稿进入复核队列并人工发布 | `diagrams/02-draft-review-queue.mmd` | `diagrams/02-draft-review-queue.png` |
| 03 | 外发被拦截、批准后仅执行一次 | `diagrams/03-external-send-blocked.mmd` | `diagrams/03-external-send-blocked.png` |

重新渲染（仅改图时需要，属于开发工具链）：

```bash
npm install mermaid@11.12.0
python scripts/render_diagrams.py --mermaid-js node_modules/mermaid/dist/mermaid.min.js
```

脚本依赖 Playwright 与 Chromium，输出的 PNG 至少 1400 像素宽、按图自然高度截取；生产运行时不依赖它们。

## 设计要点

1. 工具的执行路径由注册期的副作用等级决定，运行时不能临时升降级；
2. `external_send` 永不自动执行，只能进复核队列并由非发起人人工确认；
3. 有效权限 = 发起人权限 ∩ Agent 声明权限，缺一即拒绝；
4. 金额只引用已审核台账，运行时不提供加减乘除；
5. 每个被拒绝的步骤都写审计，拒绝码稳定、可统计。

## 边界

本仓库是设计草案与验证骨架：身份、台账、模型网关均以接口或配置桩表示，未接入真实系统；
复核队列为单进程内存实现，仅用于演示状态机与拒绝路径，不承担生产持久化职责。

## 用途

内部架构评审材料，随 S6-PLAN-012 提交。
