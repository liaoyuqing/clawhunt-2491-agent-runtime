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

## 2. 工具注册表与分级

注册表是运行时的唯一工具入口，条目字段：`name`、`side_effect`、`dispatch_mode`、`permission_point`、
`input_schema`、`summary`。三档副作用与判定条件的完整规则见 `docs/tool-grading.md`，此处只列结论：

| 等级 | 执行路径 | 是否自动 |
| --- | --- | --- |
| `read_only` | 直接调用，返回结果 | 是 |
| `draft_write` | 以 `publish=False` 写草稿，再建复核条目 | 草稿可自动，发布需人工 |
| `external_send` | 不调用工具，只建复核条目，人工批准后执行 | 否，永不自动 |

`dispatch_mode` 与等级强绑定：只读必须是 `auto`，草稿必须是 `draft_only`，外发必须是 `review_only`。
注册期不匹配直接抛错终止启动，把误配挡在第一次调用之前。

注册表对外只暴露两个方法：`register(spec, handler)` 与 `invoke(name, payload, context)`，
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

审计是**一步一行、只追加**的 JSON Lines，字段封闭为 25 个，顺序固定，与 `reference/audit.py` 的
`AUDIT_FIELDS` 逐项一致。字段名、类型、必填、来源、示例与保留期的完整表格见
[`docs/audit-fields.md`](audit-fields.md)。

写入约定：

- 工具返回或抛错后立即写，复核决定与执行各写一行；
- 写审计失败向上抛出，业务不得继续，宁可不做也不留空白；
- 入参出参只落摘要与摘要指纹，原文不落盘；
- 密钥类值按键名与形态双重脱敏，替换为固定替换标记。

保留：明细在线 180 天，冷归档 2 年；涉及外发与金额的记录归档 3 年；token 聚合指标 400 天。

## 6. 模型接入

运行时只认**统一网关**，不直连模型厂商：

| 配置项 | 必填 | 说明 |
| --- | --- | --- |
| `MODEL_GATEWAY_BASE_URL` | 是 | 网关地址，必须为 https |
| `MODEL_GATEWAY_API_KEY` | 是 | 网关签发的调用凭据，只在进程环境变量中 |
| `MODEL_ID` | 是 | 逻辑模型 id，由网关路由到具体版本 |

约束：

1. 凭据不进入代码、配置仓库、日志与审计；配置对象的 `repr` 与状态接口只输出掩码；
2. 网关地址只接受 https：任何 `http://` 一律在加载期报错，没有放行开关，也没有按环境覆盖的例外；
3. 超时由运行时统一设置（连接 5 秒、读 60 秒），重试只对幂等的取数请求开放一次；
4. token 计量以网关返回为准，缺失按 0 记并标记，不用本地估算替代；
5. 网关不可用时降级为“只读工具可继续、写与外发全部暂停”，不静默重试到超时。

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
| `reference/executor.py` | 第 2、5 节 | 三步分派、审计写入 |
| `reference/queue.py` | 第 2 节 | 复核状态机与审批资格 |
| `reference/money.py` | 第 4 节 | 台账引用与展示 |
| `reference/audit.py` | 第 5 节 | 字段常量、摘要、脱敏 |
| `reference/model_gateway.py` | 第 6 节 | 网关配置加载与健康检查 |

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
