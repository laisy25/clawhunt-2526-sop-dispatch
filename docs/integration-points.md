# 对接点（S2-IAM / S2-CRM / 通知桩）

本单只实现「SOP 待办派发与执行人解析」，上下游按项目约定先用接口桩/本地投影，真实接口属于其它工单。
下面写清每处对接点、字段契约与替换方式，集成时不需要改派发逻辑。

## 1. S2-IAM：员工、岗位与在岗状态

本单读取的员工字段（`app/models.py::Employee`，只读投影）：

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `id` | UUID | 执行人标识，写进 `sop_todo.assignee_employee_id` |
| `org_id` / `site_id` | UUID | 数据范围：只在本组织、本会所内解析 |
| `role_code` | str | 岗位：与步骤 `exec_role` 比较（如 `membership_manager` / `site_manager`） |
| `employment_status` | enum | `active` / `disabled` / `leaving` / `on_leave`；只有 `active` 可被派发 |
| `deleted_at` | timestamptz | 软删除；已删除员工等同不可用 |

替换方式：把 `ExecutorResolver._get_employee`、`_lock_site_role_candidates`、会所主管查询三处换成
S2-IAM 的只读接口（缓存 60 秒即可；派发前必须重新校验状态，不能只用缓存），解析顺序不动。
S2-IAM 不可用时派发直接失败并回滚，不降级成「随便找个人」。

## 2. S2-CRM：会员企业与负责人

本单读取的 CRM 字段（`MemberCompany`，只读投影）：

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `id` | UUID | `sop_instance.object_id` |
| `owner_employee_id` | UUID? | 业务对象负责人；解析路径 ② 用它 |
| `facts` | JSONB | condition 取数的业务事实（会员等级、行业、员工数等） |
| `org_id` / `site_id` | UUID | 数据范围 |

替换方式：`Dispatcher._load_business_object` 与 `_condition_context` 改为调用 S2-CRM 的对象详情接口，
返回同样的 `owner_employee_id` + `facts` 即可。`facts` 的 key 由 CRM 字典定义，本单不复制字典。

## 3. 通知接口（桩）

`SOP_NOTIFY_WEBHOOK_URL` 为空时只用 `LocalLogSink` 写 `notification_log`，不联网。
配置后 `HttpNotificationSink` POST 如下 JSON（`Content-Type: application/json`）：

```json
{
  "todo_id": "…",
  "instance_id": "…",
  "step_no": 3,
  "title": "方案确认",
  "assignee_employee_id": "…",
  "assignee_name": "会员经理示例",
  "org_id": "…",
  "site_id": "…",
  "channel": "stub",
  "template": "sop_todo_assigned"
}
```

真实通道（企业微信/短信）只需实现 `NotificationSink.send`，返回 `sent` 或 `failed`；
失败只把 `notification_log.status` 置为 `failed` 并记录 `error`，待办照常生成——
补发由后续重试工单消费 `notification_log`（本单不做重试调度）。

## 4. 上游调用方

派发入口是 `POST /api/v1/sop/instances/{id}/dispatch`，由 SOP 工作台在「步骤完成/跳过」后触发，
或由定时任务扫 `sop_instance.status='active'` 的实例。重复调用是幂等的，可以安全重试。
