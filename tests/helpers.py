"""测试辅助：建实例、取待办、统计。"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.domain.dispatcher import Dispatcher, StepSpec
from app.models import SopTodo


def step(
    step_no: int,
    title: str = "",
    exec_role: str = "membership_manager",
    *,
    fixed_assignee_id: uuid.UUID | None = None,
    depends_on: list[int] | None = None,
    condition: dict | None = None,
) -> StepSpec:
    return StepSpec(
        step_no=step_no,
        title=title or f"步骤 {step_no}",
        exec_role=exec_role,
        fixed_assignee_id=fixed_assignee_id,
        depends_on=depends_on or [],
        condition=condition,
    )


def make_instance(
    dispatcher: Dispatcher,
    factory,
    company,
    steps: list[StepSpec],
    *,
    org_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    template_code: str = "member_onboarding",
):
    return dispatcher.create_instance(
        org_id=org_id or factory.org_id,
        site_id=site_id or factory.site_id,
        template_code=template_code,
        object_type="member_company",
        object_id=company.id,
        steps=steps,
    )


def todos_of(session, instance_id: uuid.UUID) -> list[SopTodo]:
    return list(
        session.execute(
            select(SopTodo)
            .where(SopTodo.instance_id == instance_id, SopTodo.deleted_at.is_(None))
            .order_by(SopTodo.step_no)
        )
        .scalars()
        .all()
    )


def todo_by_no(session, instance_id: uuid.UUID) -> dict[int, SopTodo]:
    return {todo.step_no: todo for todo in todos_of(session, instance_id)}


def open_counts(session, employee_ids) -> dict:
    from app.models import OPEN_TODO_STATUSES

    rows = session.execute(
        select(SopTodo.assignee_employee_id, SopTodo.status).where(
            SopTodo.assignee_employee_id.in_(list(employee_ids)),
            SopTodo.status.in_(OPEN_TODO_STATUSES),
            SopTodo.deleted_at.is_(None),
        )
    ).all()
    counts: dict = {employee_id: 0 for employee_id in employee_ids}
    for employee_id, _status in rows:
        counts[employee_id] = counts.get(employee_id, 0) + 1
    return counts
