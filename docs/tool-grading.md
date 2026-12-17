# 工具分级规则

本文是 `docs/agent-runtime-architecture.md` 第 2、3 节的展开：定义三档副作用等级、每档的判定条件、
执行路径与拒绝行为，并给出复核队列的状态机。实现对应 `reference/registry.py` 与 `reference/executor.py`。

## 一、分级原则

分级只看**副作用的可逆性与边界**，不看调用方是谁、也不看模型“觉得”是否安全：

1. **可逆性**：读操作天然可逆；写草稿可丢弃；对外发送、付款、签约不可撤回。
2. **边界**：不跨进程、不跨组织、不触达第三方系统的操作，风险低于跨边界操作。
3. **可否认性**：一旦发生就难以证明“本不该发生”的动作，必须有人工确认作为责任锚点。

等级在**注册期**确定并随工具版本固化。运行时只能按等级选路径，不能由调用参数、提示词或模型输出临时升降级。

## 二、三档等级

| 等级 | 定义 | 典型工具 | 自动执行 |
| --- | --- | --- | --- |
| `read_only` | 只读取平台内已有数据，无任何写副作用，不触达外部系统 | 客户查询、订单详情、台账读取、报表取数 | 是 |
| `draft_write` | 只写草稿区或复核队列，不写正式业务表，不触达外部系统 | 报价草稿、回复草稿、变更申请草稿 | 草稿可自动生成，发布必须人工确认 |
| `external_send` | 会触达组织外部或产生不可撤回的业务后果 | 邮件/短信外发、合同用印、付款指令、对外 API 回调 | **否，永不自动** |

## 三、判定条件

判定按顺序进行，命中即定级；三档的条件互斥，不允许“既是只读又要外发”这种混合声明。

| 等级 | 判定条件（全部满足才归入该档） |
| --- | --- |
| `read_only` | ① 只读已有数据；② 不写任何存储；③ 不触发外部请求；④ 重复执行结果一致（幂等） |
| `draft_write` | ① 写入目标仅为草稿区/复核队列；② 不更新正式业务表；③ 不触达外部系统；④ 草稿可被丢弃且无残留业务承诺 |
| `external_send` | 满足任一：① 出组织边界（邮件、短信、第三方接口）；② 产生不可撤回的业务承诺（用印、付款、下单）；③ 修改对外可见状态 |

混合场景按**最高档**处理：例如“读取合同并发送给客户”包含外发，整条工具按 `external_send` 注册，
不允许拆成两步后让第一步“顺手”发送。

## 四、执行路径与拒绝行为

| 等级 | 判定条件 | 执行路径 | 拒绝行为 | 审计 status |
| --- | --- | --- | --- | --- |
| `read_only` | 见第三节 | 运行时直接调用 handler，返回结果 | 未登记、未声明、越权、超时、超额时直接拒绝，handler 不被调用 | `success` / `denied` / `failed` |
| `draft_write` | 见第三节 | handler 以 `publish=False` 执行，只写草稿；随后创建复核条目 | 同上；草稿写入失败按 `failed` 记录，不重试 | `queued` / `denied` / `failed` |
| `external_send` | 见第三节 | **不调用 handler**，只创建复核条目；人工批准后由队列执行一次 | 任何直调都抛 `DirectExecutionForbidden`；未批准执行抛 `item_not_approved` | `queued` / `approved` / `executing` / `executed` / `failed` / `rejected` / `denied` |

注意最后一行：外发工具的 handler 在“计划执行”阶段一次都不会被调用。这不是靠约定，而是执行分支里
没有通向 handler 的代码路径（见 `reference/executor.py` 的 `_dispatch`）。

## 五、注册表与注册期校验

注册表条目（`ToolSpec`）字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tool_name` | string | 全局唯一，与审计字段同名，形如 `域.对象.动作`，小写，至少两段 |
| `side_effect` | enum | `read_only` / `draft_write` / `external_send` |
| `dispatch_mode` | enum | `auto` / `draft_only` / `review_only`，必须与等级匹配 |
| `permission_point` | string | 调用所需最小权限点，形如 `quote.draft.write` |
| `input_schema` | object | JSON Schema，`type` 必须为 `object` |
| `summary` | string | 一句话说明，用于复核界面展示 |

注册期硬校验（不通过则进程启动失败，不允许带病上线）：

1. `tool_name` 合法且不重复；
2. `input_schema.type == "object"`；
3. `dispatch_mode` 与 `side_effect` 匹配：只读只能是 `auto`，草稿只能是 `draft_only`，外发只能是 `review_only`；
4. `permission_point` 形如 `a.b.c`，不允许空串或通配符。

第 3 条是防“误配”的关键：把外发工具写成 `auto` 会在注册期被拒绝，错误在启动时暴露，而不是在第一次误发之后。

## 六、运行时决策顺序

```text
输入：agent, principal, step(tool_name, payload)
1. 查注册表      -> 未登记：denied(tool_not_registered)，终止运行
2. 查 Agent 声明 -> 未声明：denied(tool_not_declared)，终止运行
3. 比双 org      -> agent.org_id != principal.org_id：denied(ORG_MISMATCH)，终止运行
4. 取站点交集    -> 空集，或请求站点不在交集：denied(SITE_NOT_ALLOWED)，终止运行
5. 权限点求交    -> 缺失：denied(permission_missing)，终止运行
6. 按 side_effect 分派：
   read_only     -> 调用 handler，写 success/failed
   draft_write   -> 调用 handler(publish=False)，建队列条目，写 queued
   external_send -> 不调用 handler，建队列条目，写 queued
```

第 4 步的站点集合是 `principal.allowed_sites ∩ agent.allowed_sites`。Agent 侧授权只是**权限上限**，
不是权限来源：两侧必须同时覆盖目标站点。任一侧为空都是空集，空集表示全部拒绝，**绝不解释为“不限制”**；
交集为空与“请求站点不在交集”共用同一个拒绝码，调用方无法从差异里推断授权面。

顺序固定带来两个好处：拒绝码稳定可统计；越权在产生任何副作用之前就被拦下。任何一步 denied 都终止本次运行，
不继续执行后续步骤，避免“前面失败、后面继续写”的半成品状态。

## 七、external_send 永不自动的五道闸门

| 闸门 | 位置 | 拦截内容 | 失败表现 |
| --- | --- | --- | --- |
| ① 注册期 | `ToolRegistry.register` | 外发工具声明为自动执行 | 启动失败 `RegistrationError` |
| ② 运行期 | `AgentRuntime._dispatch` | 计划阶段直接调用外发 handler | 分支不进入 handler，只建队列 |
| ③ 调用入口 | `ToolRegistry.invoke` | 集成方绕过运行时直调 | `DirectExecutionForbidden` |
| ④ 状态机 | `ReviewQueue.execute` | 未批准的条目执行 | `QueueStateError(item_not_approved)` |
| ⑤ 审批资格 | `ReviewQueue._guard_decision` | 发起人自批、无审批权限点、跨 org 审批 | 拒绝并写 `denied` 审计 |

五道闸门之间没有“后门”路径：队列执行时直接从注册表取 handler，但入口仍然要求条目处于 `approved`，
而 `approved` 只能由具备独立审批权限点、且不是发起人的人写入。

## 八、复核队列状态机

状态集合：`pending`、`approved`、`executing`、`executed`、`failed`、`rejected`。
`executing` 是执行中的中间态，`executed`、`failed`、`rejected` 是终态；`failed` 不回退到 `approved`，
崩溃或执行失败后不自动重试，人工重新发起必须新建队列条目。

| 当前状态 | 动作 | 操作人 | 守卫条件 | 下一状态 | 审计 status |
| --- | --- | --- | --- | --- | --- |
| `pending` | 批准 | 复核人 | 具备 `<permission_point>.approve`；非发起人；同 org | `approved` | `approved` |
| `pending` | 驳回 | 复核人 | 同上，另需填写理由 | `rejected` | `rejected` |
| `approved` | 认领执行 | 运行时（人工触发） | 锁内确认仍是 `approved`，随即置 `executing` | `executing` | `executing` |
| `executing` | 执行成功 | 运行时 | handler 正常返回 | `executed` | `executed` |
| `executing` | 执行失败 | 运行时 | handler 抛错 | `failed`（终态，不可重试） | `failed` |
| `rejected` | 任意 | 任意 | 终态 | 不变 | `denied` |
| `executed` | 任意 | 任意 | 终态 | 不变 | `denied` |
| `pending` / `approved` / `executing` / `executed` / `failed` / `rejected` | 直接执行 | 任意 | 非 `approved` | 不变 | `denied` |
| `failed` | 任意 | 任意 | 终态 | 不变 | `denied` |

实现补充：

- **自批禁止**：审批人与发起人相同即拒绝，避免“自己写草稿自己放行”。
- **职责分离**：审批权限点（`.approve`）与调用权限点分离，能发起不等于能放行。
- **跨组织禁止**：审批人 org 必须与条目 org 相同，跨组织审批一律拒绝。
- **执行至多一次**：`execute()` 在同一把 `threading.RLock` 内完成「检查 `approved` → 置 `executing` → 记 `executing` 审计」，
  随后在锁外调用 handler。并发执行同一 `queue_id` 时只有一个线程能认领，另一个得到 `item_not_approved`，handler 调用计数恒为 1。
- **失败即终态**：handler 抛错后条目落到 `FAILED`，写 `failed` 审计并抛 `ReviewExecutionError`；再次执行抛 `item_not_approved`，
  不会二次外发。进程在 `executing` 中崩溃同样不重试，人工重新发起需新建条目。
- **重复决议**：对非 `pending` 条目再次批准或驳回，拒绝码固定为 `item_not_pending`。
- **幂等**：同一 `queue_id` 成功执行后再次执行会被终态挡住，不会重复外发。

## 九、拒绝行为矩阵

| 场景 | 拒绝码 | 是否留痕 | 调用方可见信息 |
| --- | --- | --- | --- |
| 工具未登记 | `tool_not_registered` | 是 | 工具名 + 拒绝码 |
| 工具未在 Agent 工具清单 | `tool_not_declared` | 是 | 工具名 + 拒绝码 |
| 跨组织调用（双 org 不一致） | `ORG_MISMATCH` | 是 | 拒绝码，不回显对方组织详情 |
| 站点不在交集内（含任一侧空集、交集为空） | `SITE_NOT_ALLOWED` | 是 | 拒绝码 |
| 权限点缺失 | `permission_missing` | 是 | 缺失的权限点名称 |
| 步数超限 | `max_steps_exceeded` | 是 | 计划步数与上限 |
| 运行超时 | `run_timeout` | 是 | 超时值 |
| token 超预算 | `token_budget_exceeded` | 是 | 已消耗与预算 |
| 工具执行异常 | `tool_error` | 是 | 异常类型名，不含堆栈与业务数据 |
| 条目重复决议 | `item_not_pending` | 是 | 当前状态 |
| 未批准就执行 | `item_not_approved` | 是 | 当前状态 |
| 发起人自批 | `self_approval_forbidden` | 是 | 审批人 id 与拒绝码 |
| 审批人缺权限点 | `approver_permission_missing` | 是 | 缺失的 `.approve` 权限点 |
| 审批人跨组织 | `approver_org_mismatch` | 是 | 拒绝码 |
| 复核执行失败 | `execution_failed` | 是 | 异常类型名，条目落到 `failed` 终态，不重试 |

所有拒绝都返回稳定拒绝码，不把内部堆栈、SQL、上游响应体透给调用方；
完整上下文只进审计，供复盘使用。

## 十、等级变更流程

| 变更 | 要求 | 生效方式 |
| --- | --- | --- |
| 低风险升为高风险（如只读改为外发） | 注册表变更单 + 安全评审 | 下一个版本生效，旧运行中的计划按旧等级执行完 |
| 高风险降为低风险 | 禁止直接改注册表；先下线旧工具，再以新名字注册 | 新名字重新走评审，旧名字保留只读别名 |
| 新增工具 | 提供 `input_schema`、权限点、副作用说明、拒绝用例 | 注册期校验 + 单测通过后上线 |
| 修改权限点 | 同步更新 IAM 授权与 Agent 声明 | 两侧同时生效，否则调用方会收到 `permission_missing` |

等级不允许通过配置热更新，也不允许按环境覆盖：测试环境与生产环境的行为必须一致，否则演示通过、线上失控。

## 十一、与代码的映射

| 规则 | 实现位置 | 守护测试 |
| --- | --- | --- |
| 等级定义 | `reference/models.py` 的 `SideEffect`、`DispatchMode` | `tests/test_grading.py` |
| 注册期校验 | `reference/registry.py` 的 `REQUIRED_DISPATCH`、`ToolRegistry.register` | `tests/test_grading.py` |
| 直调拒绝 | `reference/registry.py` 的 `ToolRegistry.invoke` | `tests/test_grading.py` |
| 分派逻辑 | `reference/executor.py` 的 `AgentRuntime._dispatch` | `tests/test_grading.py` |
| 状态机 | `reference/queue.py` 的 `ReviewQueue` | `tests/test_queue.py` |
| 拒绝留痕 | `reference/executor.py` 的 `_record`、`reference/queue.py` 的 `_guard` | `tests/test_permissions.py`、`tests/test_queue.py` |
| 权限与站点求交 | `reference/permissions.py` 的 `resolve_scope` | `tests/test_permissions.py` |
| 注册表字段命名 | `reference/models.py` 的 `ToolSpec.tool_name`、`reference/registry.py` 的 `ToolRegistry.register` | `tests/test_grading.py` |

## 十二、评审检查清单

- [ ] 新增工具的 `side_effect` 是否有第三人能复述的判定理由；
- [ ] `external_send` 是否只声明 `review_only`，且没有“临时允许自动”的分支；
- [ ] 审批权限点是否与调用权限点分离，审批人是否可能等于发起人；
- [ ] 拒绝路径是否都写了审计，拒绝码是否稳定；
- [ ] 草稿发布是否只在 `publish=True`（队列执行）时发生。
