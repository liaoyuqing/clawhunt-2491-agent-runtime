# Agent 运行时架构草案（S6-PLAN-012）

| 项目 | 内容 |
| --- | --- |
| 文档版本 | 1.0（草案，待架构评审） |
| 范围 | 单组织内、以工具调用为边界的 Agent 运行时：定义、注册、鉴权、金额、审计、模型接入 |
| 依赖 | 身份与权限由 S2-IAM 下发；金额以 S5 台账为唯一来源；模型经统一网关调用 |
| 不在范围 | 多 Agent 协作编排、长任务断点恢复、前端控制台实现 |

## 0. 结论摘要

运行时只做四件事：**按定义装配 Agent、按注册表分派工具、按最小权限拦截、按固定 schema 留痕**。
其余能力（流程编排、界面、报表）都建在这四件事之上，不反向侵入运行时。

设计不变量（任何实现都不得违反，违反即视为缺陷）：

1. 工具的执行路径由注册期的副作用等级决定，运行时不得临时改变；
2. `external_send` 永不自动执行，只能进入复核队列并由他人人工确认；
3. 有效权限 = 发起人权限 ∩ Agent 声明权限，二者缺一即拒绝；
4. 金额只能引用已审核台账，运行时不做算术推导；
5. 每个被拒绝的步骤都留审计，拒绝码稳定、可统计。

## 1. Agent 定义

Agent 是一份**声明式配置**，不含可执行代码。运行时按定义装配工具清单与额度，装配失败即拒绝启动该 Agent。

```json
{
  "agent_id": "renewal-assistant",
  "purpose": "续约报价草稿与客户通知草稿",
  "org_id": "org-demo-001",
  "model_alias": "private-instruct-v2",
  "tools": ["crm.account.read", "quote.draft.create", "mail.external.send"],
  "permission_points": ["crm.account.read", "quote.draft.write", "mail.send"],
  "allowed_sites": ["site-demo-east"],
  "max_steps": 8,
  "run_timeout_s": 90.0,
  "token_budget": 15000
}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `agent_id` | string | 是 | 无 | 小写字母、数字与连字符，2–48 位，全局唯一 |
| `purpose` | string | 是 | 无 | 一句话职责；进入复核界面供审批人判断 |
| `org_id` | string | 是 | 无 | 所属组织；跨组织调用在第一步就被拒绝 |
| `model_alias` | string | 是 | 无 | 模型别名，不是地址也不是密钥 |
| `tools` | string[] | 是 | 无 | 允许调用的工具名，必须已在注册表登记；去重后不得为空 |
| `permission_points` | string[] | 是 | 无 | Agent 自身具备的权限点，参与与发起人的求交 |
| `allowed_sites` | string[] | 否 | 空表示没有站点 | Agent 被授权的站点集合；也是权限上限，必须与发起人授权求交。空列表与缺省都是空集（全部拒绝），不是“不限制”，显式 `[""]` 视为非法 |
| `max_steps` | integer | 否 | 10 | 单次运行最大步数，取值 1–50 |
| `run_timeout_s` | number | 否 | 120.0 | 单次运行墙钟上限，取值 1–600 |
| `token_budget` | integer | 否 | 20000 | 单次运行 token 预算，取值 1–200000 |

校验规则：

- 字段缺失、类型不符、取值越界一律拒绝装配，并给出字段名；
- `tools` 中任意一个未在注册表登记，整个 Agent 拒绝装配（不做“跳过未知工具”的降级）；
- `permission_points` 只声明 Agent 自身能力，不代表已授权给发起人；
- 额度类字段取运行时的**最小值**：定义值、组织策略值、全局上限三者取小。

生命周期：`草稿 → 评审 → 启用 → 冻结 → 下线`。冻结只禁止新建运行，已有运行可以走完；
下线后定义保留只读快照，用于复盘历史审计。

### 1.1 供员工 AI 助手与管家共用

同一个 `AgentRuntime`、`ToolRegistry`、`ReviewQueue` 与 `AuditLog` 可以同时承接两类用途：**员工 AI 助手**（员工处理本人业务）与**管家**（受权为管理者准备日程、待办与会议材料）。共用的是运行时与治理链路，不是身份、工具清单或授权范围：每个用途单独声明一个 `AgentSpec`，装配、求交、复核与审计都按各自的 `agent_id` 进行。

**员工 AI 助手（employee-ai-assistant）**

```json
{
  "agent_id": "employee-ai-assistant",
  "purpose": "员工日常业务助手：查客户、查制度、准备报价草稿与外发申请",
  "org_id": "org-demo-001",
  "model_alias": "private-instruct-v2",
  "tools": ["crm.account.read", "docs.knowledge.read", "quote.draft.create", "mail.external.send"],
  "permission_points": ["crm.account.read", "docs.knowledge.read", "quote.draft.write", "mail.external.send"],
  "allowed_sites": ["site-demo-east"],
  "max_steps": 8,
  "run_timeout_s": 90.0,
  "token_budget": 15000
}
```

**管家（executive-butler）**

```json
{
  "agent_id": "executive-butler",
  "purpose": "受权为管理者准备日程、待办与会议草稿，并提交外发申请",
  "org_id": "org-demo-001",
  "model_alias": "private-instruct-v2",
  "tools": ["calendar.schedule.read", "task.todo.read", "meeting.brief.draft", "mail.external.send"],
  "permission_points": ["calendar.schedule.read", "task.todo.read", "meeting.brief.write", "mail.external.send"],
  "allowed_sites": ["site-demo-hq"],
  "max_steps": 8,
  "run_timeout_s": 90.0,
  "token_budget": 15000
}
```

样例里的工具名与站点是按本小节用途举的示意值，启用前仍须逐个在注册表登记（含 `external_send` 的 `review_only` 校验）并由 IAM 实际授权对应站点。

**发起人身份从哪里来**

- 员工 AI 助手：发起人是当前登录并实际使用助手的员工本人。S2-IAM 按其会话与角色下发 `actor_id`、`org_id`、`site_id`、`allowed_sites`、`permission_points`；助手不因服务某个部门、上级或“公用”而获得额外权限。
- 管家：能否代表管理者发起，由 S2-IAM 的验签结果决定，运行时不内置“管家=管理员”的身份。管理者本人直接下达指令时，发起人就是该管理者本人；定时汇总或经委托任务触发时，发起人是委托票据所载的主体，票据由 IAM 校验委托关系、范围与有效期后下发，运行时只信验签后的 `Principal`。若由服务账号发起，则使用 IAM 为该服务账号单独签发的 `actor_id` 与最小权限，不借用任何个人的会话或身份。
- 两者都不从记忆、提示词或 Agent 定义里“恢复”身份；每次运行开始取一次 IAM 快照，运行中途的授权变更不改变本次运行，下一次运行重新取快照。

**可用工具与权限继承差异**

| 维度 | 员工 AI 助手 | 管家 |
| --- | --- | --- |
| 可用工具 | `crm.account.read`、`docs.knowledge.read`（只读，自动）、`quote.draft.create`（草稿，入队）、`mail.external.send`（外发，仅入队）；不含日程、待办与会议工具 | `calendar.schedule.read`、`task.todo.read`（只读，自动）、`meeting.brief.draft`（草稿，入队）、`mail.external.send`（外发，仅入队）；不含客户账户、制度检索与报价草稿工具 |
| 权限点上限 | `crm.account.read`、`docs.knowledge.read`、`quote.draft.write`、`mail.external.send` | `calendar.schedule.read`、`task.todo.read`、`meeting.brief.write`、`mail.external.send` |
| 站点上限 | `site-demo-east` | `site-demo-hq`（委托只覆盖总部站点时，取交集后仅保留这一站点） |
| 权限继承与差异 | `effective_points = 发起员工权限点 ∩ Agent 声明权限点`，`effective_sites = 员工授权站点 ∩ Agent 授权站点`；不继承上级、管理员或同事的权限；员工未被授权外部发送时，即使助手声明 `mail.external.send` 也拒绝 | 同一交集公式，`∩` 的另一侧是 IAM 委托票据（或管理者本人会话）给出的权限点与站点；只在委托范围与有效期内有效，不继承管理者未委托的权限，不因“管家”称呼获得全组织范围 |

- 两个 Agent 的 `tools` 与 `permission_points` 互不复用：助手声明的工具不会出现在管家定义中，反之亦然；运行时按传入的 Agent 定义逐次校验。即使两者都声明 `mail.external.send`，也各自仍要满足发起人权限点与站点交集。
- 草稿与发布路径相同：`draft_write` 以 `publish=False` 只写草稿后入复核队列；`external_send` 不调用 handler，只建队列条目。审批人来自 IAM 独立下发的复核主体，审批权限点要求 `<permission_point>.approve` 且 `approver.actor_id != initiator.actor_id`；管家或员工助手自身都没有自批捷径。
- 审计都在同一套 25 字段里按 `agent_id` 区分，每次运行追加一行 `run.summary`（见第 5 节与 `docs/audit-fields.md`），便于按用途分别统计 token 与耗时，又能按组织、发起人、站点合并复盘。

## 2. 工具注册表与分级

注册表是运行时的唯一工具入口，条目字段：`tool_name`、`side_effect`、`dispatch_mode`、`permission_point`、
`input_schema`、`summary`。三档副作用与判定条件的完整规则见 `docs/tool-grading.md`，此处只列结论：

| 等级 | 执行路径 | 是否自动 |
| --- | --- | --- |
| `read_only` | 直接调用，返回结果 | 是 |
| `draft_write` | 以 `publish=False` 写草稿，再建复核条目 | 草稿可自动，发布需人工 |
| `external_send` | 不调用工具，只建复核条目，人工批准后执行 | 否，永不自动 |

`dispatch_mode` 与等级强绑定：只读必须是 `auto`，草稿必须是 `draft_only`，外发必须是 `review_only`。
注册期不匹配直接抛错终止启动，把误配挡在第一次调用之前。

注册表对外只暴露两个方法：`register(spec, handler)` 与 `invoke(tool_name, payload, context)`，
其中 `invoke` 对 `external_send` 一律拒绝，集成方无法绕过运行时直调外发工具。

## 3. 权限继承与最小权限

一次调用涉及三方权限，缺一不可：

| 主体 | 提供什么 | 缺失后果 |
| --- | --- | --- |
| 发起人（S2-IAM） | `actor_id`、`org_id`、`site_id`（本次请求站点）、`allowed_sites`（该主体被授权的站点集合）、权限点集合 | 身份无效、站点集合为空或目标站点未获授权，整个运行拒绝 |
| Agent 定义 | Agent 自身权限点集合、`allowed_sites`（Agent 被授权的站点集合） | 装配期即校验 |
| 工具注册表 | 该工具要求的最小权限点 | 调用期校验 |

有效权限点与有效站点都按下式求交，**不是并集，也不接受任何一侧的兜底**：

```text
effective_points = principal.permission_points ∩ agent.permission_points
effective_sites  = principal.allowed_sites   ∩ agent.allowed_sites
允许调用 iff principal.org_id == agent.org_id
        且 principal.site_id ∈ effective_sites
        且 tool.permission_point ∈ effective_points
```

求交的意图是：发起人再高的权限，也不能让一个只被授权“读客户”的 Agent 去发邮件；
Agent 再全能，也不能替一个没有该权限的发起人越权。

**Agent 只是权限上限，不是权限来源。** Agent 定义里的 `org_id` 与 `allowed_sites` 描述的是“最多能做到
哪里”，不能替发起人取得他本来没有的站点；反过来，发起人自己的授权也放大不了 Agent 的范围。两侧必须
同时覆盖目标站点，缺任何一侧都拒绝——否则一个在某站点有本地权限的主体，就能借一个未被授予该站点的
Agent 完成操作，这正是 confused deputy 越权。

`allowed_sites` 为空表示**没有任何站点**，等价于全部拒绝，绝不解释为“不限制”。三种情况——两侧都为空、
只有一侧为空、两侧都非空但交集为空——结果都是同一个空集：`resolve_scope` 返回的 `allowed_sites` 为空，
请求被 403 拒绝（`SITE_NOT_ALLOWED`）。所以不存在“没填就是全放开”的兜底语义。

判定顺序：先比 `principal.org_id` 与 `agent.org_id`，不一致返回 `ORG_MISMATCH`（403）；再求站点交集，
目标站点不在交集内（含交集为空、请求未带站点）返回 `SITE_NOT_ALLOWED`（403）；最后才看权限点。
跨组织与跨站点都在调用前拦截，不依赖下游系统兜底。

拒绝顺序固定为：工具未登记 → 工具未声明 → 组织不一致 → 站点不在交集 → 权限点缺失。
顺序固定使拒绝码可统计，也保证“越权”永远先于“参数错误”被报出。

与 IAM 的对接契约（本草案只约定形状，不实现 IAM）：运行时接收一个已验签的身份对象，`allowed_sites`
由 IAM 下发，运行时只求交、不推导、不缓存；每次运行开始取一次快照，运行中途授权变更不改变本次运行，
下一次运行重新取快照。

## 4. 金额规则

金额只允许**引用**，不允许计算。运行时不提供加减乘除，避免模型“顺手算一下”导致对账缺口。

```text
MoneyRef { ledger_entry_id, amount_minor, currency }
Resolved  { ledger_entry_id, amount_minor, currency, display }
```

规则：

1. 金额必须来自已审核的台账条目，未审核条目一律拒绝；
2. 引用金额与台账金额不一致、币种不一致、条目不存在，全部拒绝，不做四舍五入修正；
3. 展示文本由 `format_minor` 统一生成（千分位、两位小数），禁止拼字符串；
4. 审计只记录台账引用与展示文本，不记录模型的中间推算过程；
5. 需要合计、折扣、汇率时，由台账或计价服务给出新条目，运行时只负责引用新条目。

拒绝码：`amount_missing`、`amount_mismatch`、`currency_mismatch`、`ledger_not_approved`、`ledger_entry_missing`。

## 5. 审计字段

审计是**一步一行 + 每次运行一行运行级汇总（`run.summary`）**、只追加的 JSON Lines，字段封闭为 25 个，顺序固定，与 `reference/audit.py` 的
`AUDIT_FIELDS` 逐项一致。字段名、类型、必填、来源、示例与保留期的完整表格见
[`docs/audit-fields.md`](audit-fields.md)。

写入约定：

- 工具返回或抛错后立即写，复核决定与执行各写一行；
- 每次运行结束（正常完成、步骤拒绝/失败、超时或超额中止、计划级拒绝）追加唯一一行 `run.summary`：`step_index=0`，`status` 取运行终态 `completed`/`denied`/`failed`，`tokens_in`/`tokens_out` 为该 `run_id` 此前全部审计行的合计，`duration_ms` 为整次运行单调时钟耗时；复用 25 个字段，不新增字段，详见 [`docs/audit-fields.md`](audit-fields.md)；
- 写审计失败向上抛出，业务不得继续，宁可不做也不留空白；
- 入参出参只落摘要与摘要指纹，原文不落盘；
- 密钥类值按键名与形态双重脱敏，替换为固定替换标记。

保留：明细在线 180 天，冷归档 2 年；涉及外发与金额的记录归档 3 年；token 聚合指标 400 天。

## 6. 模型接入

运行时只认**统一模型网关**，不直连任何模型厂商，也不保存厂商 API Key。网关必须是**客户私有部署**（客户自有或专属环境）或**境内合规网关**（部署在境内、运营与数据流经合规评估的网关）；**不向境外发送数据**，没有境外直连、跨境代理或跨境回退路径。

| 配置项 | 必填 | 说明 |
| --- | --- | --- |
| `MODEL_GATEWAY_BASE_URL` | 是 | 登记过的客户私有部署或境内合规网关地址，必须为 https |
| `MODEL_GATEWAY_API_KEY` | 是 | 网关签发的调用凭据，只在进程环境变量中 |
| `MODEL_ID` | 是 | 逻辑模型 id，由网关路由到具体版本 |

调用约束：

1. 凭据不进入代码、配置仓库、日志与审计；配置对象的 `repr`、`describe` 与 `health` 只输出掩码 `***` 与 `api_key_present`，不返回密钥；
2. 网关地址只接受 https：任何 `http://` 一律在加载期报错，没有放行开关，也没有按环境覆盖的例外；
3. 超时由运行时统一设置（连接 5 秒、读 60 秒），重试只对幂等的取数请求开放一次；
4. token 计量以网关返回为准，缺失按 0 记并标记，不用本地估算替代；
5. 网关不可用时降级为“只读工具可继续、写与外发全部暂停”，不静默重试到超时。

**不得出境的数据**：提示词（系统提示词与用户消息）、模型补全与推理内容、工具入参和出参（含原文、`input_summary`/`output_summary`、摘要与指纹）、草稿与复核备注、审计记录、Agent 定义与工具清单、发起人/审批人身份与站点标识、`model_alias`、token 计量与网关调用日志，均不得发送、镜像或备份到境外。它们只能留在客户私有部署或境内合规网关及其境内运维链路；境外远程访问、境外 SaaS 模型 API、境外遥测、CDN、日志/指标采集与跨境对象存储一律禁止。

**落实办法（部署方控制）**：

- 网关准入登记：组织维护唯一网关登记表，逐项登记 `base_url` 域名、部署位置（客户私有或境内合规）、合规评估结论与有效期、运营责任人、批准时间与适用范围。只允许登记过的私有或境内网关地址进入配置；配置中心/发布流水线在发布前把 `MODEL_GATEWAY_BASE_URL` 与登记表比对，未登记、已过期、指向境外或归属不明即阻断发布。参考骨架的 `model_gateway.load()` 只覆盖 env 校验与 https 校验，不代替该登记表校验。
- 部署前检查：核对网关归属与部署位置、合规评估在有效期内；解析并核对 `base_url` 域名、DNS 解析结果、TLS 证书由登记主体持有；出口代理/防火墙默认拒绝其它出站，只放行已登记网关域名的 443；确认网关、代理、日志、监控、备份均不接入境外上游或境外采集端；确认凭据只经环境变量或密钥注入，不写配置仓库与镜像。
- 网络层纵深防御：出口防火墙/SASE 或出口代理按登记域名做 allowlist 并记录出站目标；阻断未登记域名、境外解析与境外代理。即使应用配置被误改，境外出站仍被网络策略拦截。
- 核查与留痕：上线与每次变更后运行 `model_gateway.health()` 健康检查并复核返回的 `base_url`、`api_key_present` 与固定掩码；定期抽查出口代理/防火墙日志与网关访问日志，确认目标域名和解析地址均在登记表内且无境外访问；抽查审计记录确认无凭据原文、无未脱敏的入出参落盘；发现未登记网关、境外流量或跨境备份时，立即暂停相关调用（模型网关不可用时只读可继续、写与外发暂停）、轮换凭据并按合规事件上报，修复后重新评审才可恢复。

## 7. 两实现选项对比与推荐

| 维度 | 方案 A：自研轻量运行时 | 方案 B：引入开源编排框架 |
| --- | --- | --- |
| 私有化部署 | 单进程 + 标准库，无外部中间件，离线可跑 | 需 Python 运行时与图状态存储，部分能力依赖外部服务 |
| 可审计性 | 执行路径自持，审计字段与拒绝码完全可控 | 内部状态与回调多，需大量 hook 才能补齐字段，易漏 |
| 依赖体积 | 零第三方依赖，交付物可整包审阅 | 框架与传递依赖数十个包，升级与漏洞面更大 |
| 学习成本 | 需自写调度与重试，约 1–2 周上手 | 文档与生态完善，概念与部署约 2–3 周 |

**推荐方案 A：自研轻量运行时。**

理由：

1. 本阶段的核心诉求是“可审计 + 不可自动外发”，这两点恰好是框架最不透明的地方，自研的每一条拒绝路径都能被测试覆盖；
2. 交付环境以私有化单机为主，零依赖意味着部署与升级不引入额外审批链；
3. 运行时的边界已经收敛为四个动作，代码量可控，维护成本低于框架的版本跟进成本。

不适用的场景：需要复杂多 Agent 图编排、长任务断点恢复、可视化调试面板时，方案 A 需要自建大量基础设施，
此时应选方案 B，并把本文的权限、分级、审计规则作为框架之上的约束层，而不是放弃这些规则。

## 8. 关键时序

三张图分别覆盖“可直接自动”的只读查询、需要人工确认的草稿发布、以及外发被拦截，源文件与渲染结果同目录存放。

### 8.1 只读查询

调用方 → 运行时 → 权限校验（双 org 一致 → 站点取交集 → 权限点）→ 注册表 → 数据源，
全程无写副作用，失败只留审计不重试。

- 源文件：[`diagrams/01-readonly-query.mmd`](diagrams/01-readonly-query.mmd)
- 渲染图：[`diagrams/01-readonly-query.png`](diagrams/01-readonly-query.png)

### 8.2 草稿进复核队列

草稿以 `publish=False` 生成，条目进入 `pending`；他人批准后变 `approved`；执行线程在锁内把条目置为 `executing`，handler 以 `publish=True` 落正式表后置 `executed`；
驳回则进入终态 `rejected`，不可再执行。发起人自批、缺审批权限点、跨组织审批都被拒绝并留痕。
校验阶段同样先取站点交集，交集为空或目标站点不在交集内时，草稿连生成机会都没有。

- 源文件：[`diagrams/02-draft-review-queue.mmd`](diagrams/02-draft-review-queue.mmd)
- 渲染图：[`diagrams/02-draft-review-queue.png`](diagrams/02-draft-review-queue.png)

### 8.3 外发被拦截

计划阶段 `external_send` 不触达工具，只建队列（`pending`）；未批准执行被 `item_not_approved` 挡住；
批准后（`approved`）由执行线程原子认领为 `executing`，handler 成功置 `executed`、抛错置 `failed`，驳回则停在 `rejected`；
重复执行被终态挡住，不会二次外发。

- 源文件：[`diagrams/03-external-send-blocked.mmd`](diagrams/03-external-send-blocked.mmd)
- 渲染图：[`diagrams/03-external-send-blocked.png`](diagrams/03-external-send-blocked.png)

### 8.4 复核状态机与至多一次执行

状态迁移固定为 `pending -> approved | rejected` 与 `approved -> executing -> executed | failed`：

```text
pending --批准--> approved --认领--> executing --成功--> executed
   |                    |                  `--异常--> failed
   `--驳回--> rejected
```

执行至多一次：`executed` 与 `failed` 是终态，`executing` 中崩溃同样不自动重试，人工重新发起需新建队列条目。
`ReviewQueue.execute()` 在同一把锁内完成「检查 `approved` → 置 `executing` → 写 `executing` 审计」，handler 在锁外调用；
并发执行同一 `queue_id` 时只有一个线程能认领，其余得到 `item_not_approved`，handler 调用计数恒为 1。
失败时条目落到 `failed` 并写 `failed` 审计，不回退到 `approved`，因此不存在重试导致的二次外发。

## 9. 参考实现

`reference/` 是与本文一一对应的可运行骨架，只用标准库，用于证明规则可实现、拒绝路径真的存在：

| 模块 | 对应章节 | 职责 |
| --- | --- | --- |
| `reference/models.py` | 第 1 节 | 枚举与数据结构、额度上限 |
| `reference/permissions.py` | 第 3 节 | 权限求交与作用域检查 |
| `reference/registry.py` | 第 2 节 | 注册期校验、直调拒绝 |
| `reference/executor.py` | 第 2、5 节 | 三步分派、审计写入、运行级汇总 `run.summary` |
| `reference/queue.py` | 第 2 节 | 复核状态机与审批资格 |
| `reference/money.py` | 第 4 节 | 台账引用与展示 |
| `reference/audit.py` | 第 5 节 | 字段常量、摘要、脱敏 |
| `reference/model_gateway.py` | 第 6 节 | 网关配置加载与健康检查（仅 env/https/掩码；登记表与出站 allowlist 由部署方落实） |

运行方式（在仓库根目录）：

```bash
python -m reference.demo
python -m unittest discover -s tests -v
```

`reference.demo` 演示三类工具三种行为，并打印审计行与不变式自检结果；测试覆盖定义校验、分级、权限、
状态机、金额、审计与文档一致性。

## 10. 风险与后续演进

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 审批人不在线导致外发积压 | 业务时效下降 | 队列超时提醒与升级路径，但不允许超时自动放行 |
| 长任务中断后重跑产生重复外发 | 重复触达客户 | 外发以 `queue_id` 幂等，执行前查终态 |
| 审计量增长快 | 存储成本上升 | 明细 180 天后转冷归档，聚合指标单独保留 |
| 模型给出错误参数 | 草稿质量下降 | 草稿必须人工确认；参数 schema 在注册期收紧 |
| schema 演进破坏兼容 | 历史审计不可读 | 审计带 `schema_version`，读取端按版本解析 |

后续工作：补多 Agent 编排边界、接入真实 IAM 与台账、增加按组织的额度策略、把复核队列做成可观测指标。

以上为草案，待评审确认后进入实现排期。
