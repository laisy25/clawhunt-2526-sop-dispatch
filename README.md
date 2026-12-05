# SOP 待办派发与执行人解析

会员空间平台「SOP 引擎与工作台」模块的后端基础件：给定一次 SOP 运行的步骤配置，
按固定顺序解析执行人、按依赖关系门控待办生成、按条件跳过步骤，并在派发后调用通知接口（桩）。

本机实跑：**99 passed**（PostgreSQL 16.9 + Python 3.14 + SQLAlchemy 2 + Alembic），
完整输出见 [`evidence/tests.txt`](evidence/tests.txt)；GitHub Actions（PostgreSQL 16 service）同配置跑绿：
<https://github.com/laisy25/clawhunt-2526-sop-dispatch/actions/runs/47577052161>。

## 目录

```
app/
  config.py            只从环境变量读配置（SOP_DATABASE_URL / SOP_NOTIFY_WEBHOOK_URL）
  db.py                引擎与会话
  models.py            employee / member_company / sop_instance / sop_step / sop_todo / notification_log
  errors.py            领域错误 → HTTP 状态映射
  domain/
    resolver.py        ★ 执行人解析器（四段顺序 + 在岗状态过滤 + 岗位级 advisory lock）
    dispatcher.py      ★ 派发服务（依赖门控、condition 跳过、建待办、通知）
    condition.py       condition 求值（all/any/not + 11 个叶子算子）
    notification.py    通知桩：LocalLog / HTTP / 内存三种 sink
  api/
    routes.py          REST 接口
    schemas.py         请求/响应形状
    deps.py            会话与通知桩装配
  main.py              FastAPI 装配与异常映射
alembic/versions/0001_sop_dispatch.py   建表 + 部分唯一索引 + 检查约束
tests/                 99 条用例（解析路径 / 状态过滤 / 依赖 / 条件 / 轮转 / 通知 / 幂等 / HTTP / 迁移）
docs/integration-points.md              S2-IAM / S2-CRM / 通知接口对接点
scripts/collect_evidence.py             跑测试并写 evidence/tests.txt
evidence/tests.txt                      本机实跑输出
```

## 一、执行人解析顺序

`ExecutorResolver.resolve(step, business_object)` 严格按 ①→④ 执行，命中即返回；
每一段落空都会往 `sop_todo.resolution_trace` 写一条原因，审计时能看到「为什么没派给某人」。

| 顺序 | 规则 | 命中后 `resolution_path` | 落空原因示例 |
| --- | --- | --- | --- |
| ① | 步骤配置了固定执行人，且该员工在岗、属于同组织同会所 | 1 | `fixed_assignee_missing` / `fixed_assignee_not_active:on_leave` / `fixed_assignee_other_site` |
| ② | 业务对象（会员企业）负责人存在，且其岗位与步骤 `exec_role` 一致 | 2 | `owner_role_mismatch:leasing_manager!=membership_manager` / `owner_not_active:disabled` |
| ③ | 本会所该岗位的**在岗**成员中，进行中待办最少者 | 3 | `no_active_member_in_role` |
| ④ | 本会所会所主管（`role_code='site_manager'`，在岗） | 4，且 `unassigned_fallback=true` | `no_site_manager` → 建一条 `assignee=null` 的待办，等人工认领 |

**在岗过滤**贯穿全部四段：`disabled`（已停用）、`leaving`（离职中）、`on_leave`（请假中）
以及 `deleted_at IS NOT NULL` 的员工，既不进入候选人池，也不会因为「固定执行人」配置而绕过检查。
固定执行人不可用时**继续往下走**，而不是把待办硬塞给一个请假的人。

## 二、依赖门控与并行

- 步骤的 `depends_on` 是同一实例内的 `step_no` 列表；只有这些步骤的待办状态为 `done` 或 `skipped`，
  才会生成当前步骤的待办，否则该步骤进入本次派发的 `deferred`，带上 `waiting_for`。
- 同一批里没有依赖的步骤一起生成（`created` 一次返回多条），不需要按顺序逐条调用。
- 依赖在同一批派发内被判为 `skipped` 时，视为已终态，后续步骤可以立刻生成——避免「条件不满足」
  把下游步骤卡到下一次人工触发。
- 创建实例时就做静态校验：重复 `step_no`、自依赖、未知依赖、依赖成环、空步骤全部拒绝（422）。

## 三、condition 与 skipped 待办

condition 是随步骤配置下发的 JSONB，支持 `all` / `any` / `not` 组合，叶子算子：
`eq ne in not_in gt gte lt lte exists not_exists contains`。

- 求值为假：直接生成 `status='skipped'`、`skip_reason='不满足条件'` 的待办（文案就是这五个字），
  `assignee=null`、`resolution_path=null`，**不发通知**；它在下游依赖里算作已跳过。
- 求值器对「字段缺失」按不满足处理；但表达式写错（未知算子、缺 `field`、`in` 的 value 不是数组、
  同时出现 `all` 和 `any`）一律抛配置错误（HTTP 422 `invalid_condition`），不允许静默跳过——
  否则待办会悄悄消失，是最难查的一类线上事故。

## 四、轮转公平

路径 ③ 每次选「进行中待办（`pending` + `in_progress`）最少」的成员；同分时选最久没接单的人，
再同分用员工 id 兜底，保证同一份数据下结果确定。连续派发 10 条时，同岗位成员的最多与最少差 ≤1
（3 人 → 4/3/3，2 人 → 5/5，4 人 → 3/3/2/2）。

并发安全分两层：

1. 同一实例：`SELECT … FROM sop_instance … FOR UPDATE` 锁实例行，串行化本实例的派发；
2. 同一会所同一岗位的跨实例派发：`pg_advisory_xact_lock(hashtext('sop-dispatch:{site}:{role}'))`
   加岗位级锁，再把候选人 `SELECT … FOR UPDATE` 锁住，避免两个 SOP 同时读到同一个「最少待办」快照。

## 五、REST 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 存活探针 |
| POST | `/api/v1/sop/instances` | 建实例 + 步骤（校验依赖与条件） |
| GET | `/api/v1/sop/instances/{id}` | 实例详情 |
| GET | `/api/v1/sop/instances/{id}/steps` | 步骤配置 |
| POST | `/api/v1/sop/instances/{id}/dispatch` | 派发（幂等；返回 created / reused / deferred / notifications） |
| GET | `/api/v1/sop/instances/{id}/todos` | 实例下的待办 |
| GET | `/api/v1/sop/todos/{id}` | 待办详情 |
| POST | `/api/v1/sop/todos/{id}/complete` | 完成待办 |
| POST | `/api/v1/sop/todos/{id}/skip` | 跳过待办（必须写原因） |

错误响应统一为 `{"code": "...", "message": "..."}`：参数/配置错误 422，找不到 404，状态冲突 409。

## 六、数据与迁移

业务表统一列：`id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at`，
全部软删除。`sop_todo` 上有两条关键约束：

- 部分唯一索引 `ux_sop_todo_step_live (step_id) WHERE deleted_at IS NULL`：一个步骤同时只能有一条活动待办；
- 检查约束 `resolution_path BETWEEN 1 AND 4`、`status IN (pending,in_progress,done,skipped)`。

金额相关字段本单不涉及；没有新增任何金额列。

## 七、运行与测试

```bash
# 1) 建库（示例端口按本机实际改）
createdb -h 127.0.0.1 -p 5432 sop_dispatch

# 2) 安装依赖
python -m pip install -r requirements-dev.txt

# 3) 迁移
export SOP_DATABASE_URL=postgresql+psycopg://sop_app:REPLACE_ME@127.0.0.1:5432/sop_dispatch
python -m alembic upgrade head

# 4) 起服务
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080

# 5) 跑测试（必须指向独立测试库：用例会 drop schema 重建）
export TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5437/sop_dispatch_test
python -m pytest

# 6) 重新生成证据（UTF-8 / LF）
python scripts/collect_evidence.py
```

`pytest.ini` 固定 `testpaths=tests`，不加 `-q`，这样最后一行保留 `N passed` 汇总，便于验收核对。

## 八、配置（全部来自环境变量）

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `SOP_DATABASE_URL`（或 `DATABASE_URL`） | 是 | — | 业务库连接串 |
| `SOP_NOTIFY_WEBHOOK_URL` | 否 | 空 | 通知桩地址；空 = 只写本地日志，不联网 |
| `SOP_NOTIFY_TIMEOUT_SECONDS` | 否 | 3.0 | 通知 HTTP 超时 |
| `SOP_DISPATCH_LOCK_TIMEOUT_MS` | 否 | 3000 | 锁等待上限（写进连接参数，超时快速失败） |
| `SOP_TIMEZONE` | 否 | Asia/Shanghai | 业务时区 |

示例见 `.env.example`。代码里没有写死任何密钥、客户名称或真实企业信息；测试数据全部虚构。

## 九、幂等与失败语义

- 重复派发只做校对：已有活动待办的步骤进入 `reused`，不重复建单（部分唯一索引是最后一道保险）。
- 通知在待办事务提交后发送：发送失败只把 `notification_log.status` 记为 `failed` 并保留 `error`，
  不影响待办本身；补发由后续重试工单消费该表。
- 解析不到任何执行人（连会所主管都没有）时仍建待办，`unassigned_fallback=true`、`assignee=null`，
  让工作台的「未分配」列表能捞到，而不是把步骤悄悄丢掉。
- 实例结束（`status='completed'`）后拒绝再派发（409）。

## 十、验收对照

| 验收原文 | 用例 | 结论 |
| --- | --- | --- |
| 四种解析路径各有测试并命中预期执行人 | `tests/test_resolver_paths.py`（7 条） | 通过 |
| 已停用与请假中的员工不会被派发 | `tests/test_employee_status.py`（12 条，含 disabled/leaving/on_leave 参数化） | 通过 |
| 第 3 步只在第 1、2 步都完成或跳过后才生成待办 | `tests/test_dependencies.py`（11 条） | 通过 |
| condition 不满足的步骤生成 skipped 待办且原因正确 | `tests/test_condition_skip.py`（7 条）+ `tests/test_condition.py`（24 条） | 通过 |
| 连续派发 10 个待办时同岗位成员的待办数差不超过 1 | `tests/test_round_robin.py`（7 条） | 通过 |

此外还有通知桩（6 条）、幂等/唯一约束（7 条）、HTTP 契约（11 条）、迁移体检（7 条）。

## 十一、不含项

- 不做 SOP 模板设计器、不做步骤编排画布（属于工作台前端工单）；
- 不做通知重试调度、不做消息模板渲染（本单只调用桩并落日志）；
- 不做 S2-IAM 的身份认证与数据范围判定（只读取其员工投影，按 org/site 过滤）；
- 不做 CRM 对象写入与商机流转；
- 不做定时兜底派发任务（入口已幂等，可由调度工单直接复用）。

## 十二、对接点

见 [`docs/integration-points.md`](docs/integration-points.md)：员工/岗位/在岗状态、CRM 负责人与 facts、
通知接口 payload，以及替换成真实服务时需要改的三处函数。
