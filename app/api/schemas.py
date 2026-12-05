"""请求/响应模型：只做形状校验，业务规则在 domain 层。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_no: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=160)
    exec_role: str = Field(min_length=1, max_length=64)
    fixed_assignee_id: uuid.UUID | None = None
    depends_on: list[int] = Field(default_factory=list)
    condition: dict[str, Any] | None = None


class InstanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    org_id: uuid.UUID
    site_id: uuid.UUID
    template_code: str = Field(min_length=1, max_length=64)
    object_type: str = Field(default="member_company", max_length=64)
    object_id: uuid.UUID
    steps: list[StepIn] = Field(min_length=1)
    created_by: uuid.UUID | None = None


class TodoOut(BaseModel):
    id: uuid.UUID
    instance_id: uuid.UUID
    step_id: uuid.UUID
    step_no: int
    title: str
    status: str
    skip_reason: str | None
    resolution_path: int | None
    unassigned_fallback: bool
    assignee_employee_id: uuid.UUID | None
    resolution_trace: list[dict[str, Any]]
    created_at: datetime

    @classmethod
    def of(cls, todo: Any) -> "TodoOut":
        return cls(
            id=todo.id,
            instance_id=todo.instance_id,
            step_id=todo.step_id,
            step_no=todo.step_no,
            title=todo.title,
            status=todo.status,
            skip_reason=todo.skip_reason,
            resolution_path=todo.resolution_path,
            unassigned_fallback=todo.unassigned_fallback,
            assignee_employee_id=todo.assignee_employee_id,
            resolution_trace=todo.resolution_trace,
            created_at=todo.created_at,
        )


class InstanceOut(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    template_code: str
    object_type: str
    object_id: uuid.UUID
    status: str
    created_at: datetime


class DispatchOut(BaseModel):
    instance_id: uuid.UUID
    created: list[TodoOut]
    reused: list[TodoOut]
    deferred: list[dict[str, Any]]
    notifications: list[dict[str, Any]]


class SkipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)
