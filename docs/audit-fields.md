# 审计字段定义（审计事件 schema 1.0）

本文定义 Agent 运行时每一步、每一次复核动作要落盘的审计记录。字段清单是**封闭集合**：
`reference/audit.py` 的 `AUDIT_FIELDS` 与本文表格逐项同序，`tests/test_docs.py` 会解析本表并断言两侧完全相等，
任何新增或改名都必须先改本文、再改代码，避免文档与实现漂移。

## 一、写入模型

| 项目 | 约定 |
| --- | --- |
| 粒度 | 一步一行；复核动作（批准、驳回、执行、拒绝）各追加一行，不覆盖原行 |
| 存储 | 仅追加（append-only）的 JSON Lines；一行一个完整 JSON 对象，字段顺序固定 |
| 主键 | `(run_id, step_index, status)` 不唯一，改用 `event_id` 内部自增；对外检索用 `run_id` + `step_index` + `queue_id` |
| 写入时机 | 工具调用返回或抛错之后立即写；复核决定与执行各写一行；写入失败向上抛出，业务不得继续 |
| 不可变 | 已写记录不允许 UPDATE；纠错只能追加一条带 `deny_code=corrected` 的更正记录 |
| 时钟 | 统一 UTC，ISO 8601 毫秒精度，后缀 `Z`；机器时区不参与 |

## 二、字段表

| 字段名 | 类型 | 必填 | 来源 | 示例 | 保留期 |
| --- | --- | --- | --- | --- | --- |
| `schema_version` | string | 是 | 运行时固定写入 | `1.0` | 随行 |
| `run_id` | string | 是 | 运行时生成，一次运行一个 | `run-9e730ad0e0ad` | 随行 |
| `step_index` | integer | 是 | 计划序号，从 1 开始；运行级拒绝写 0 | `2` | 随行 |
| `agent_id` | string | 是 | Agent 定义 | `renewal-assistant` | 随行 |
| `tool_name` | string | 是 | 注册表键；计划级拒绝写 `plan.rejected` | `quote.draft.create` | 随行 |
| `side_effect` | enum | 条件必填 | 注册表；未登记工具为空 | `draft_write` | 随行 |
| `dispatch_mode` | enum | 条件必填 | 注册表；未登记工具为空 | `draft_only` | 随行 |
| `actor_id` | string | 是 | 发起人身份（S2-IAM 下发） | `user-sales-42` | 随行 |
| `org_id` | string | 是 | 发起人身份 | `org-demo-001` | 随行 |
| `site_id` | string | 否 | 发起人身份；总部账号可为空 | `site-demo-east` | 随行 |
| `permission_point` | string | 条件必填 | 注册表声明的调用权限点 | `quote.draft.write` | 随行 |
| `input_digest` | string | 否 | 入参规范化 JSON 的 SHA-256 前 16 位 + 字节数 | `sha256:01c0c92d1678f0fa:78` | 随行 |
| `input_summary` | string | 否 | 脱敏后的入参摘要，最多 200 字符 | `{"ledger_entry_id":"LE-2026-0001"}` | 随行 |
| `output_digest` | string | 否 | 出参规范化 JSON 的 SHA-256 前 16 位 + 字节数 | `sha256:4a81248cb25f067d:132` | 随行 |
| `output_summary` | string | 否 | 脱敏后的出参摘要；拒绝时为拒绝说明 | `草稿已生成并进入复核队列` | 随行 |
| `status` | enum | 是 | 运行时或队列写入，见第三节 | `queued` | 随行 |
| `deny_code` | string | 否 | 拒绝原因码，成功时为空 | `permission_missing` | 随行 |
| `queue_id` | string | 条件必填 | 复核队列主键；进入队列的步骤必填 | `rq-b6c92c7796` | 随行 |
| `approver_id` | string | 条件必填 | 复核动作的操作人 | `user-review-07` | 随行 |
| `tokens_in` | integer | 是 | 模型侧计量，缺失写 0 | `180` | 明细随行，聚合 400 天 |
| `tokens_out` | integer | 是 | 模型侧计量，缺失写 0 | `90` | 明细随行，聚合 400 天 |
| `duration_ms` | integer | 是 | 运行时单调时钟差值，四舍五入 | `12` | 随行 |
| `started_at` | string | 是 | 步骤开始时刻（UTC） | `2026-12-10T15:50:19.739Z` | 随行 |
| `ended_at` | string | 是 | 步骤结束或拒绝时刻（UTC） | `2026-12-10T15:50:19.751Z` | 随行 |
| `model_alias` | string | 是 | Agent 定义里的模型别名，不是密钥或地址 | `private-instruct-v2` | 随行 |

“随行”指与审计明细同寿命：在线热存 180 天，之后转冷归档保留 2 年；其中 `side_effect=external_send`
或涉及金额引用的记录，归档期延长到 3 年，便于对账与合规抽查。token 计量的逐日聚合指标单独保留 400 天。

## 三、status 枚举与含义

| status | 写入方 | 含义 | 是否终态 |
| --- | --- | --- | --- |
| `success` | 运行时 | read_only 工具执行成功 | 是 |
| `queued` | 运行时 | draft_write 已落草稿或 external_send 已入队，均未产生外部副作用 | 否（后续有复核动作） |
| `denied` | 运行时、队列 | 权限、作用域、额度、审批资格或状态机校验失败 | 是 |
| `approved` | 队列 | 复核人批准，等待执行 | 否（进入待执行） |
| `executing` | 队列 | 执行线程已在锁内认领，handler 尚未返回；同一队列条目不会被并发执行 | 否（不重复执行） |
| `executed` | 队列 | 人工确认后执行完成，终态 | 是 |
| `failed` | 运行时、队列 | 工具抛错；复核执行失败时条目落到 FAILED 终态，不重试 | 运行时步骤不重试；复核执行为终态 |
| `rejected` | 队列 | 复核人驳回，终态 | 是 |

## 四、摘要与脱敏规则

1. **摘要不落原文**：`input_summary` / `output_summary` 由 `summarise()` 生成，先按键名脱敏，再按形态脱敏，
   然后压成单行、截断到 200 字符，截断时追加固定后缀。
2. **按键名脱敏**：键名命中 `api_key`、`token`、`secret`、`password`、`authorization`、`cookie` 时，值一律替换为 `[redacted]`。
3. **按形态脱敏**：长度不少于 24、无空白、同时含字母与数字的字符串按凭据处理，同样替换为 `[redacted]`。
4. **摘要不可逆推**：`input_digest` 只保留 SHA-256 前 16 位与原始字节数，用于比对“同一次调用”，不用于还原内容。
5. **模型密钥永不入审计**：模型网关的地址、密钥、模型 id 中，只有 `model_alias` 进入审计；密钥的存在性检查结果也只进状态页，不进审计行。

## 五、索引与查询

| 查询场景 | 索引 | 返回 |
| --- | --- | --- |
| 复盘一次运行 | `run_id` | 该运行的全部步骤行与复核行，按 `step_index` 与写入顺序 |
| 追一条外发 | `queue_id` | 入队、批准/驳回、执行四类行 |
| 查越权 | `(org_id, status, deny_code)` | 指定组织内的所有拒绝事件 |
| 对账金额 | `input_summary` 中的台账引用 + `side_effect` | 金额引用与最终展示文本的对应关系 |

## 六、与实现的一致性

- 字段常量：`reference/audit.py` 的 `AUDIT_FIELDS`、`REQUIRED_FIELDS`。
- 写入路径：`reference/executor.py` 的 `AgentRuntime._record`、`reference/queue.py` 的 `ReviewQueue._record`。
- 脱敏：`reference/audit.py` 的 `redact`、`summarise`、`digest`。
- 守护测试：`tests/test_audit.py` 断言字段顺序、必填校验、摘要长度、脱敏效果与 JSONL 往返；
  `tests/test_docs.py` 解析本文表格并与 `AUDIT_FIELDS` 逐项比对。

## 七、保留与销毁

| 阶段 | 时长 | 存储 | 可读性 |
| --- | --- | --- | --- |
| 热存 | 180 天 | 审计库主表 | 在线可查 |
| 冷归档 | 2 年（外发与金额行 3 年） | 对象存储，按月分片 | 按 `run_id` 检索后可读 |
| 销毁 | 到期后 30 天内 | 物理删除 | 不可恢复；销毁动作本身另写一条系统审计 |

销毁只按时间与类目执行，不允许按 `actor_id` 或 `org_id` 定向删除单条记录；
如遇合规冻结，按 `run_id` 打冻结标记，冻结期内不参与销毁批次。
