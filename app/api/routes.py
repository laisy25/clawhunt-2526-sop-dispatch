"""REST 路由。"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_dispatcher, get_session
from app.api.schemas import (
    DispatchOut,
    InstanceIn,
    InstanceOut,
    SkipIn,
    StepIn,
    TodoOut,
)
from app.domain.dispatcher import Dispatcher, StepSpec
from app.errors import NotFoundError
from app.models import SopInstance, SopStep, SopTodo

router = APIRouter(prefix="/api/v1/sop", tags=["sop"])


def _instance_out(instance: SopInstance) -> InstanceOut:
    return InstanceOut(
        id=instance.id,
        org_id=instance.org_id,
        site_id=instance.site_id,
        template_code=instance.template_code,
        object_type=instance.object_type,
        object_id=instance.object_id,
        status=instance.status,
        created_at=instance.created_at,
    )


def _notification_out(log: Any) -> dict[str, Any]:
    return {
        "id": str(log.id),
        "todo_id": str(log.todo_id),
        "channel": log.channel,
        "status": log.status,
        "error": log.error,
        "payload": log.payload,
    }


@router.post("/instances", status_code=201, response_model=InstanceOut)
def create_instance(
    payload: InstanceIn, dispatcher: Dispatcher = Depends(get_dispatcher)
) -> InstanceOut:
    steps = [
        StepSpec(
            step_no=item.step_no,
            title=item.title,
            exec_role=item.exec_role,
            fixed_assignee_id=item.fixed_assignee_id,
            depends_on=list(item.depends_on),
            condition=item.condition,
        )
        for item in payload.steps
    ]
    instance = dispatcher.create_instance(
        org_id=payload.org_id,
        site_id=payload.site_id,
        template_code=payload.template_code,
        object_type=payload.object_type,
        object_id=payload.object_id,
        steps=steps,
        created_by=payload.created_by,
    )
    return _instance_out(instance)


@router.get("/instances/{instance_id}", response_model=InstanceOut)
def get_instance(
    instance_id: uuid.UUID, session: Session = Depends(get_session)
) -> InstanceOut:
    instance = session.execute(
        select(SopInstance).where(
            SopInstance.id == instance_id, SopInstance.deleted_at.is_(None)
        )
    ).scalar_one_or_none()
    if instance is None:
        raise NotFoundError("SOP 实例不存在")
    return _instance_out(instance)


@router.get("/instances/{instance_id}/steps", response_model=list[dict[str, Any]])
def list_steps(
    instance_id: uuid.UUID, session: Session = Depends(get_session)
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(SopStep)
        .where(SopStep.instance_id == instance_id, SopStep.deleted_at.is_(None))
        .order_by(SopStep.step_no)
    ).scalars()
    return [
        {
            "id": str(step.id),
            "step_no": step.step_no,
            "title": step.title,
            "exec_role": step.exec_role,
            "fixed_assignee_id": str(step.fixed_assignee_id)
            if step.fixed_assignee_id
            else None,
            "depends_on": step.depends_on,
            "condition": step.condition,
        }
        for step in rows
    ]


@router.post("/instances/{instance_id}/dispatch", response_model=DispatchOut)
def dispatch_instance(
    instance_id: uuid.UUID, dispatcher: Dispatcher = Depends(get_dispatcher)
) -> DispatchOut:
    result = dispatcher.dispatch(instance_id)
    return DispatchOut(
        instance_id=result.instance_id,
        created=[TodoOut.of(todo) for todo in result.created],
        reused=[TodoOut.of(todo) for todo in result.reused],
        deferred=result.deferred,
        notifications=[_notification_out(log) for log in result.notifications],
    )


@router.get("/instances/{instance_id}/todos", response_model=list[TodoOut])
def list_todos(
    instance_id: uuid.UUID, session: Session = Depends(get_session)
) -> list[TodoOut]:
    rows = session.execute(
        select(SopTodo)
        .where(SopTodo.instance_id == instance_id, SopTodo.deleted_at.is_(None))
        .order_by(SopTodo.step_no)
    ).scalars()
    return [TodoOut.of(todo) for todo in rows]


@router.get("/todos/{todo_id}", response_model=TodoOut)
def get_todo(todo_id: uuid.UUID, session: Session = Depends(get_session)) -> TodoOut:
    todo = session.execute(
        select(SopTodo).where(SopTodo.id == todo_id, SopTodo.deleted_at.is_(None))
    ).scalar_one_or_none()
    if todo is None:
        raise NotFoundError("待办不存在")
    return TodoOut.of(todo)


@router.post("/todos/{todo_id}/complete", response_model=TodoOut)
def complete_todo(
    todo_id: uuid.UUID, dispatcher: Dispatcher = Depends(get_dispatcher)
) -> TodoOut:
    return TodoOut.of(dispatcher.complete_todo(todo_id))


@router.post("/todos/{todo_id}/skip", response_model=TodoOut)
def skip_todo(
    todo_id: uuid.UUID, payload: SkipIn, dispatcher: Dispatcher = Depends(get_dispatcher)
) -> TodoOut:
    return TodoOut.of(dispatcher.skip_todo(todo_id, payload.reason))
