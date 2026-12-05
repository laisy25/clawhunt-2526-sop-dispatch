"""派发服务：依赖门控 → condition 判定 → 执行人解析 → 建待办 → 通知（桩）。

关键规则：
  * 步骤的 depends_on 全部「完成或跳过」后才生成待办；没有依赖的步骤同批并行生成；
  * condition 不满足时生成 status=skipped、skip_reason=「不满足条件」的待办，
    这样它在下游依赖看来就是「已跳过」，不会卡住后续步骤；
  * 一个步骤同时只允许存在一条未删除的待办（部分唯一索引兜底），
    重复派发只做幂等校对，不重复建单；
  * 同一实例的派发先拿实例行锁，跨实例的岗位轮转在解析器里拿岗位级 advisory lock。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.condition import evaluate, validate_condition
from app.domain.notification import NotificationResult, NotificationSink
from app.domain.resolver import ExecutorResolver
from app.errors import ConflictError, NotFoundError, ValidationError
from app.models import (
    SKIP_REASON_CONDITION,
    TERMINAL_TODO_STATUSES,
    Employee,
    MemberCompany,
    NotificationLog,
    SopInstance,
    SopStep,
    SopTodo,
)


@dataclass(frozen=True)
class StepSpec:
    step_no: int
    title: str
    exec_role: str
    fixed_assignee_id: uuid.UUID | None = None
    depends_on: Sequence[int] = field(default_factory=tuple)
    condition: dict[str, Any] | None = None


@dataclass
class DispatchResult:
    instance_id: uuid.UUID
    created: list[SopTodo] = field(default_factory=list)
    reused: list[SopTodo] = field(default_factory=list)
    deferred: list[dict[str, Any]] = field(default_factory=list)
    notifications: list[NotificationLog] = field(default_factory=list)


class Dispatcher:
    def __init__(
        self,
        session: Session,
        notifier: NotificationSink | None = None,
        resolver: ExecutorResolver | None = None,
    ) -> None:
        self.session = session
        self.notifier = notifier
        self.resolver = resolver or ExecutorResolver(session)

    # ------------------------------------------------------------------ 配置
    def create_instance(
        self,
        *,
        org_id: uuid.UUID,
        site_id: uuid.UUID,
        template_code: str,
        object_type: str,
        object_id: uuid.UUID,
        steps: Sequence[StepSpec],
        created_by: uuid.UUID | None = None,
    ) -> SopInstance:
        self._validate_steps(org_id, steps)
        if object_type == "member_company":
            company = self.session.get(MemberCompany, object_id)
            if company is None or company.deleted_at is not None:
                raise NotFoundError("业务对象不存在")
            if company.org_id != org_id:
                raise ValidationError("业务对象不属于该组织")

        instance = SopInstance(
            org_id=org_id,
            site_id=site_id,
            template_code=template_code,
            object_type=object_type,
            object_id=object_id,
            created_by=created_by,
            status="active",
        )
        self.session.add(instance)
        self.session.flush()
        for spec in steps:
            self.session.add(
                SopStep(
                    org_id=org_id,
                    site_id=site_id,
                    instance_id=instance.id,
                    step_no=spec.step_no,
                    title=spec.title,
                    exec_role=spec.exec_role,
                    fixed_assignee_id=spec.fixed_assignee_id,
                    depends_on=list(spec.depends_on),
                    condition=spec.condition,
                    created_by=created_by,
                )
            )
        self.session.commit()
        self.session.refresh(instance)
        return instance

    def _validate_steps(self, org_id: uuid.UUID, steps: Sequence[StepSpec]) -> None:
        if not steps:
            raise ValidationError("SOP 至少需要一个步骤")
        numbers = [spec.step_no for spec in steps]
        if len(set(numbers)) != len(numbers):
            raise ValidationError("step_no 不能重复")
        known = set(numbers)
        for spec in steps:
            if spec.step_no <= 0:
                raise ValidationError("step_no 必须是正整数")
            if not spec.title.strip():
                raise ValidationError(f"步骤 {spec.step_no} 缺少标题")
            if not spec.exec_role.strip():
                raise ValidationError(f"步骤 {spec.step_no} 缺少 exec_role")
            for dep in spec.depends_on:
                if dep == spec.step_no:
                    raise ValidationError(f"步骤 {spec.step_no} 不能依赖自己")
                if dep not in known:
                    raise ValidationError(f"步骤 {spec.step_no} 依赖了不存在的步骤 {dep}")
            validate_condition(spec.condition)
            if spec.fixed_assignee_id is not None:
                employee = self.session.get(Employee, spec.fixed_assignee_id)
                if employee is None or employee.deleted_at is not None:
                    raise ValidationError(
                        f"步骤 {spec.step_no} 的固定执行人不存在"
                    )
                if employee.org_id != org_id:
                    raise ValidationError(
                        f"步骤 {spec.step_no} 的固定执行人不属于该组织"
                    )
        self._assert_acyclic(steps)

    def _assert_acyclic(self, steps: Sequence[StepSpec]) -> None:
        graph = {spec.step_no: list(spec.depends_on) for spec in steps}
        state: dict[int, int] = {}

        def visit(node: int) -> None:
            if state.get(node) == 1:
                raise ValidationError(f"步骤依赖存在环：{node}")
            if state.get(node) == 2:
                return
            state[node] = 1
            for dep in graph.get(node, []):
                visit(dep)
            state[node] = 2

        for number in graph:
            visit(number)

    # ------------------------------------------------------------------ 派发
    def dispatch(self, instance_id: uuid.UUID) -> DispatchResult:
        instance = self.session.execute(
            select(SopInstance)
            .where(SopInstance.id == instance_id, SopInstance.deleted_at.is_(None))
            .with_for_update()
        ).scalar_one_or_none()
        if instance is None:
            raise NotFoundError("SOP 实例不存在")
        if instance.status != "active":
            raise ConflictError("SOP 实例已结束，不能再派发")

        steps = list(
            self.session.execute(
                select(SopStep)
                .where(SopStep.instance_id == instance_id, SopStep.deleted_at.is_(None))
                .order_by(SopStep.step_no)
            )
            .scalars()
            .all()
        )
        todos = list(
            self.session.execute(
                select(SopTodo).where(
                    SopTodo.instance_id == instance_id, SopTodo.deleted_at.is_(None)
                )
            )
            .scalars()
            .all()
        )
        todo_by_step_no = {todo.step_no: todo for todo in todos}

        business_object = self._load_business_object(instance)
        context = self._condition_context(instance, business_object)

        result = DispatchResult(instance_id=instance_id)
        for step in steps:
            existing = todo_by_step_no.get(step.step_no)
            if existing is not None:
                result.reused.append(existing)
                continue

            pending_deps = [
                dep
                for dep in step.depends_on
                if dep not in todo_by_step_no
                or todo_by_step_no[dep].status not in TERMINAL_TODO_STATUSES
            ]
            if pending_deps:
                result.deferred.append(
                    {
                        "step_no": step.step_no,
                        "reason": "dependency_pending",
                        "waiting_for": sorted(pending_deps),
                    }
                )
                continue

            if not evaluate(step.condition, context):
                skipped = SopTodo(
                    org_id=step.org_id,
                    site_id=step.site_id,
                    instance_id=instance.id,
                    step_id=step.id,
                    step_no=step.step_no,
                    title=step.title,
                    assignee_employee_id=None,
                    status="skipped",
                    skip_reason=SKIP_REASON_CONDITION,
                    resolution_path=None,
                    unassigned_fallback=False,
                    resolution_trace=[{"path": 0, "outcome": "skipped", "reason": "condition_not_met"}],
                    created_by=step.created_by,
                )
                self.session.add(skipped)
                self.session.flush()
                todo_by_step_no[step.step_no] = skipped
                result.created.append(skipped)
                continue

            resolution = self.resolver.resolve(step, business_object)
            todo = SopTodo(
                org_id=step.org_id,
                site_id=step.site_id,
                instance_id=instance.id,
                step_id=step.id,
                step_no=step.step_no,
                title=step.title,
                assignee_employee_id=resolution.employee_id,
                status="pending",
                skip_reason=None,
                resolution_path=resolution.path,
                unassigned_fallback=resolution.unassigned_fallback,
                resolution_trace=[dict(item) for item in resolution.trace],
                created_by=step.created_by,
            )
            self.session.add(todo)
            self.session.flush()
            todo_by_step_no[step.step_no] = todo
            result.created.append(todo)
            result.notifications.append(self._queue_notification(todo))

        self.session.commit()
        self._deliver_notifications(result.notifications)
        return result

    # ------------------------------------------------------------------ 待办流转
    def complete_todo(self, todo_id: uuid.UUID) -> SopTodo:
        todo = self._get_open_todo(todo_id)
        todo.status = "done"
        self.session.commit()
        self.session.refresh(todo)
        return todo

    def skip_todo(self, todo_id: uuid.UUID, reason: str) -> SopTodo:
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError("跳过待办必须写明原因")
        todo = self._get_open_todo(todo_id)
        todo.status = "skipped"
        todo.skip_reason = reason
        self.session.commit()
        self.session.refresh(todo)
        return todo

    def _get_open_todo(self, todo_id: uuid.UUID) -> SopTodo:
        todo = self.session.execute(
            select(SopTodo).where(SopTodo.id == todo_id, SopTodo.deleted_at.is_(None))
        ).scalar_one_or_none()
        if todo is None:
            raise NotFoundError("待办不存在")
        if todo.status not in ("pending", "in_progress"):
            raise ConflictError(f"待办当前状态为 {todo.status}，不能再流转")
        return todo

    # ------------------------------------------------------------------ 内部
    def _load_business_object(self, instance: SopInstance) -> MemberCompany | None:
        if instance.object_type != "member_company":
            return None
        company = self.session.get(MemberCompany, instance.object_id)
        if company is None or company.deleted_at is not None:
            return None
        return company

    def _condition_context(
        self, instance: SopInstance, business_object: MemberCompany | None
    ) -> dict[str, Any]:
        owner = None
        if business_object is not None and business_object.owner_employee_id is not None:
            owner = self.session.get(Employee, business_object.owner_employee_id)
        context: dict[str, Any] = {
            "instance": {
                "template_code": instance.template_code,
                "site_id": str(instance.site_id),
                "object_type": instance.object_type,
            },
            "object": {
                "id": str(business_object.id) if business_object else None,
                "owner_employee_id": (
                    str(business_object.owner_employee_id) if business_object else None
                ),
                "owner_role_code": owner.role_code if owner is not None else None,
                "facts": dict(business_object.facts or {}) if business_object else {},
            },
        }
        return context

    def _queue_notification(self, todo: SopTodo) -> NotificationLog:
        assignee = (
            self.session.get(Employee, todo.assignee_employee_id)
            if todo.assignee_employee_id is not None
            else None
        )
        payload = {
            "todo_id": str(todo.id),
            "instance_id": str(todo.instance_id),
            "step_no": todo.step_no,
            "title": todo.title,
            "assignee_employee_id": str(todo.assignee_employee_id)
            if todo.assignee_employee_id
            else None,
            "assignee_name": assignee.name if assignee else None,
            "org_id": str(todo.org_id),
            "site_id": str(todo.site_id),
            "channel": "stub",
            "template": "sop_todo_assigned",
        }
        log = NotificationLog(
            org_id=todo.org_id,
            site_id=todo.site_id,
            todo_id=todo.id,
            channel="stub",
            status="pending",
            payload=payload,
            created_by=todo.created_by,
        )
        self.session.add(log)
        self.session.flush()
        return log

    def _deliver_notifications(self, logs: list[NotificationLog]) -> None:
        if not logs:
            return
        if self.notifier is None:
            for log in logs:
                log.status = "sent"
                log.error = None
            self.session.commit()
            return
        for log in logs:
            outcome: NotificationResult = self.notifier.send(dict(log.payload))
            log.status = outcome.status
            log.error = outcome.error
        self.session.commit()
