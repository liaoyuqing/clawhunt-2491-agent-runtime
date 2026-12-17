# Agent 运行时架构草案（S6-PLAN-012）

面向单组织私有化部署的 Agent 运行时设计草案，覆盖 Agent 定义、工具注册与分级、权限继承、金额引用、
审计留痕与模型接入六部分，并附一个只用 Python 标准库实现的可运行骨架，用来证明规则可实现、拒绝路径真实存在。

## 复现清单

仓库入库文件共 39 个 = 受控文件 38 个（本清单逐项列出，不含 README.md 自身，避免自引用）+ README.md 自身这 1 个。下表给出受控文件的路径、字节数、尺寸与 sha256 前 16 位，并给出三条复现命令与期望末行。
`scripts/verify_artifacts.py` 以本表为唯一事实源逐项核对；README.md 自身不列入（写入自己的字节数会自引用），可用目录遍历核对。
三张 PNG 的来源与重生成方式见 `docs/diagrams.md`：验收只用已提交的预置图，不需要 Node.js 或 Playwright。

| 路径 | 字节 | 尺寸 | sha256（前 16 位） | 说明 |
| --- | --- | --- | --- | --- |
| `.env.example` | 182 | — | `9ccd7b87a42de39b` | 配置变量名示例（不含任何真实凭据） |
| `.gitattributes` | 19 | — | `d60f352d0db1404c` | 行尾归一规则：任意平台检出均为 LF，复现清单的字节数才可核对 |
| `.gitignore` | 72 | — | `4c4c166150af6960` | 忽略规则（缓存、虚拟环境、日志） |
| `diagrams/01-readonly-query.mmd` | 725 | — | `d9cd9ca09f055406` | 只读查询时序源文件（含站点取交集一步） |
| `diagrams/01-readonly-query.png` | 40437 | 1589×761 | `0c3b56c9e0cbb584` | 只读查询时序渲染图 |
| `diagrams/02-draft-review-queue.mmd` | 1115 | — | `dd7d03fb92cc3168` | 草稿复核队列时序源文件（含站点取交集一步） |
| `diagrams/02-draft-review-queue.png` | 68475 | 2012×1236 | `d6baed814dadc0f5` | 草稿复核队列时序渲染图 |
| `diagrams/03-external-send-blocked.mmd` | 905 | — | `f2638968e7830cce` | 外发拦截时序源文件 |
| `diagrams/03-external-send-blocked.png` | 52191 | 1524×1070 | `380e47b02086ebc3` | 外发拦截时序渲染图 |
| `docs/agent-runtime-architecture.md` | 24922 | — | `55d94e45dadd4580` | 六部分架构正文、员工助手与管家共用场景、两方案对比与推荐、私有化/境内网关合规约束、时序与复核状态机 |
| `docs/audit-fields.md` | 11634 | — | `4665b27740a6f2ea` | 25 个审计字段表、每次运行 run.summary 汇总、含 completed/executing/failed 的状态枚举、脱敏规则与保留期 |
| `docs/diagrams.md` | 5927 | — | `fc41df83138e4b37` | 时序图预置产物、PNG 源哈希绑定与重生成工具链（版本钉死、实测记录） |
| `docs/tool-grading.md` | 13330 | — | `751218671c455050` | 三档副作用分级、tool_name 注册字段、五道闸门、至多一次执行的队列状态机与拒绝矩阵 |
| `reference/__init__.py` | 384 | — | `3b154a0123199ecd` | 参考实现包入口 |
| `reference/audit.py` | 4510 | — | `3f944c45ae119b70` | 审计字段常量、摘要指纹、脱敏与 JSONL 写入 |
| `reference/demo.py` | 8956 | — | `334a69a64d6b4f5e` | 端到端演示：三类行为、复核状态机、不变式自检 |
| `reference/executor.py` | 13731 | — | `5e16e9740a650375` | 分级执行器：三步分派、拒绝留痕、额度与超时 |
| `reference/model_gateway.py` | 2339 | — | `3c6f6e2a2476972e` | 模型网关配置：只允许 https、密钥掩码 |
| `reference/models.py` | 6313 | — | `e7fbcc100568d6ed` | 枚举与数据结构、额度上限、装配期校验 |
| `reference/money.py` | 3177 | — | `92d4edbbf4aec131` | 金额只引用台账：解析、校验与展示格式化 |
| `reference/permissions.py` | 3925 | — | `f62dd5a381ac5561` | 权限点求交与站点交集判定 resolve_scope |
| `reference/queue.py` | 10131 | — | `83a525efc3462d94` | 复核状态机：批准、驳回、原子认领执行、失败终态与审批资格 |
| `reference/registry.py` | 2856 | — | `edbd8d6cfc2a3797` | 工具注册表：注册期强校验、外发直调拒绝 |
| `requirements-optional.txt` | 204 | — | `d3b1f93142459c32` | 可选依赖：仅重生成配图用的 Playwright 版本（运行时与 CI 不需要） |
| `requirements.txt` | 216 | — | `63e8cd545b05be65` | 运行时依赖说明：仅标准库，安装项为空 |
| `scripts/render_diagrams.py` | 3360 | — | `922228c3b3e5ca0a` | 配图渲染脚本（Playwright + Mermaid，可选工具链） |
| `scripts/stamp_diagram_sources.py` | 2969 | — | `e0e4b2fe8adb5b8b` | 为 PNG 写入 SourceSHA256 源哈希（纯标准库，幂等） |
| `scripts/verify_artifacts.py` | 8194 | — | `5bcc8c7e92cd7681` | 复现清单校验器（纯标准库，核对字节、哈希、尺寸、文档锚点与 PNG 源哈希绑定） |
| `scripts/verify_diagram_sources.py` | 4146 | — | `058b0ce100db2685` | PNG 与 .mmd 的离线绑定校验器（纯标准库，校验 tEXt 与 CRC） |
| `tests/support.py` | 4907 | — | `d43143f248e5a94f` | 测试夹具：三档工具、发起人与复核人、内存审计 |
| `tests/test_agent_definition.py` | 2710 | — | `b8f51a68b190b2ac` | Agent 定义与装配期校验用例 |
| `tests/test_amounts.py` | 3245 | — | `f85e756e9678d7ac` | 金额只引用台账的规则用例 |
| `tests/test_audit.py` | 6884 | — | `fd6b71e9794230c6` | 审计字段、顺序、脱敏、保留与 run.summary 汇总用例 |
| `tests/test_docs.py` | 10244 | — | `c4ab995cf7b25dda` | 文档章节、字段表、员工助手/管家与网关合规、时序图绑定、文件数口径与清单一致性用例 |
| `tests/test_grading.py` | 7839 | — | `b2b01fb43f1ab0ad` | 三档分级、ToolSpec.tool_name 字段命名、注册期校验、直调拒绝与额度用例 |
| `tests/test_model_gateway.py` | 2805 | — | `e57045015c5fe754` | 网关配置、http 一律拒绝与密钥掩码用例 |
| `tests/test_permissions.py` | 7550 | — | `93ad6c3a83395217` | 权限点求交、站点交集、双 org 一致与越权留痕用例 |
| `tests/test_queue.py` | 7092 | — | `f8d6999938893b00` | 复核队列状态机、并发至多一次执行与失败终态用例 |

### 三条复现命令与期望末行

在仓库根目录裸跑（不设任何业务环境变量），三条命令退出码均为 0：

| 命令 | 期望末行 |
| --- | --- |
| `python -m unittest discover -s tests` | `OK`（上一行为 `Ran 102 tests`） |
| `python -m reference.demo` | `demo_ok time=<UTC 时间戳>`（行首固定为 `demo_ok`） |
| `python scripts/verify_artifacts.py` | `RESULT: PASS files=39 controlled=38 png=3 mmd=3 bound=3 hashes=38 docs=3 diagrams_mode=prebuilt` |

另有离线绑定校验命令 `python scripts/verify_diagram_sources.py`，末行为
`RESULT: PASS diagrams=3 bound=3 source_sha256_match=3`；它读 PNG 内嵌的 `SourceSHA256` 与 `.mmd` 现算的 sha256 比对，详见 `docs/diagrams.md`。

## 仓库结构

```text
docs/        三份设计文档（架构、工具分级、审计字段）+ 时序图工具链说明
diagrams/    三张时序图：Mermaid 源文件 + 渲染后的 PNG
reference/   纯标准库运行时骨架与演示
tests/       unittest 用例
scripts/     文档配图渲染、PNG 源哈希绑定与复现清单校验脚本（运行时与测试不需要第三方包）
```

## 环境

- Python 3.11 及以上；运行时与测试只依赖标准库，无需安装第三方包；
- 文档配图的重生成是可选工具链（Node.js、mermaid、Playwright），版本与命令见 `docs/diagrams.md`；CI 与验收不需要；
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
| [`docs/diagrams.md`](docs/diagrams.md) | 时序图预置产物与重生成工具链（版本钉死、实测记录） |

建议按“架构 → 分级 → 审计”的顺序阅读；三份设计文档末尾都给出对应的代码位置与守护测试，`docs/diagrams.md` 则说明配图的来源与重生成。

## 时序图

| 图 | 场景 | 源文件 | 渲染结果 |
| --- | --- | --- | --- |
| 01 | 只读查询直接执行 | `diagrams/01-readonly-query.mmd` | `diagrams/01-readonly-query.png` |
| 02 | 草稿进入复核队列并人工发布 | `diagrams/02-draft-review-queue.mmd` | `diagrams/02-draft-review-queue.png` |
| 03 | 外发被拦截、批准后仅执行一次 | `diagrams/03-external-send-blocked.mmd` | `diagrams/03-external-send-blocked.png` |

重新渲染属于可选开发工具链：依赖版本（mermaid-cli 11.12.0、mermaid 11.12.0、playwright 1.64.1）、
实测记录与命令见 [`docs/diagrams.md`](docs/diagrams.md)，可选依赖列表见 `requirements-optional.txt`。
`scripts/verify_artifacts.py` 末行的 `diagrams_mode=prebuilt` 表示验收走的是预置图路径：
只读 PNG 头与字节/哈希，不启动浏览器；CI 与验收都不需要安装上述工具链。

## 设计要点

1. 工具的执行路径由注册期的副作用等级决定，运行时不能临时升降级；
2. `external_send` 永不自动执行，只能进复核队列并由非发起人人工确认；
3. 有效权限与有效站点都取交集：发起人授权 ∩ Agent 授权，任一侧为空即拒绝，Agent 只是权限上限；
4. 金额只引用已审核台账，运行时不提供加减乘除；
5. 每个被拒绝的步骤都写审计，拒绝码稳定、可统计；
6. 复核执行至多一次：`execute()` 在锁内把 `approved` 原子认领为 `executing`，失败落到 `failed` 终态、不回退重试，不会二次外发。
7. 审计一步一行且每次运行追加唯一一行 `run.summary`，token 合计、整次耗时与运行终态按 run 汇总；
8. 模型网关只接受客户私有部署或境内合规网关，不向境外发送数据，提示词、工具入参与出参、审计均不得出境。

## 边界

本仓库是设计草案与验证骨架：身份、台账、模型网关均以接口或配置桩表示，未接入真实系统；
复核队列为单进程内存实现，仅用于演示状态机与拒绝路径，不承担生产持久化职责；进程崩溃不自动重试，
`executing` 与 `failed` 状态下人工重新发起需新建队列条目。

## 用途

内部架构评审材料，随 S6-PLAN-012 提交。
