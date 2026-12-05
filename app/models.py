"""领域模型：会员空间平台的 SOP 派发。

约定（对齐项目统一技术约定）：
  * 业务表统一带 id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at；
  * 软删除：所有查询都带 `deleted_at IS NULL`；
  * 岗位用 role_code 表示（S2-IAM 的岗位主数据不在本单范围内，本单只读它）；
  * 业务对象（会员企业）来自 S2-CRM，本单只按 id + owner_employee_id + facts 读取。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMPLOYMENT_STATUSES = ("active", "disabled", "leaving", "on_leave")
ACTIVE_EMPLOYMENT_STATUS = "active"
INACTIVE_EMPLOYMENT_STATUSES = ("disabled", "leaving", "on_leave")

TODO_STATUSES = ("pending", "in_progress", "done", "skipped")
OPEN_TODO_STATUSES = ("pending", "in_progress")
TERMINAL_TODO_STATUSES = ("done", "skipped")

RESOLUTION_FIXED = 1
RESOLUTION_OWNER = 2
RESOLUTION_ROTATION = 3
RESOLUTION_SITE_MANAGER = 4

SKIP_REASON_CONDITION = "不满足条件"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class OrgSiteMixin:
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Employee(OrgSiteMixin, Base):
    """员工（S2-IAM 的只读投影；本单不做身份与权限管理）。"""

    __tablename__ = "employee"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    role_code: Mapped[str] = mapped_column(String(64), nullable=False)
    employment_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ACTIVE_EMPLOYMENT_STATUS
    )

    __table_args__ = (
        CheckConstraint(
            "employment_status IN ('active', 'disabled', 'leaving', 'on_leave')",
            name="ck_employee_employment_status",
        ),
        Index("ix_employee_site_role_status", "site_id", "role_code", "employment_status"),
    )


class MemberCompany(OrgSiteMixin, Base):
    """会员企业（S2-CRM 对象的只读投影）。"""

    __tablename__ = "member_company"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    owner_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employee.id", name="fk_member_company_owner"), nullable=True
    )
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class SopInstance(OrgSiteMixin, Base):
    """一次 SOP 运行：挂在一个业务对象上（本单示例为会员企业）。"""

    __tablename__ = "sop_instance"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    template_code: Mapped[str] = mapped_column(String(64), nullable=False)
    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")

    __table_args__ = (
        CheckConstraint("status IN ('active', 'completed')", name="ck_sop_instance_status"),
        Index("ix_sop_instance_object", "object_type", "object_id"),
    )


class SopStep(OrgSiteMixin, Base):
    """步骤配置。depends_on 存的是同一实例内的 step_no 列表。"""

    __tablename__ = "sop_step"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instance_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sop_instance.id", name="fk_sop_step_instance", ondelete="CASCADE"),
        nullable=False,
    )
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    exec_role: Mapped[str] = mapped_column(String(64), nullable=False)
    fixed_assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employee.id", name="fk_sop_step_fixed_assignee"), nullable=True
    )
    depends_on: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    condition: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        Index(
            "ux_sop_step_instance_no_live",
            "instance_id",
            "step_no",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class SopTodo(OrgSiteMixin, Base):
    """待办。resolution_path 记录命中的解析路径（1..4），便于审计。"""

    __tablename__ = "sop_todo"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instance_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sop_instance.id", name="fk_sop_todo_instance", ondelete="CASCADE"),
        nullable=False,
    )
    step_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sop_step.id", name="fk_sop_todo_step", ondelete="CASCADE"),
        nullable=False,
    )
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    assignee_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employee.id", name="fk_sop_todo_assignee"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_path: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unassigned_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolution_trace: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'done', 'skipped')",
            name="ck_sop_todo_status",
        ),
        CheckConstraint(
            "resolution_path IS NULL OR resolution_path BETWEEN 1 AND 4",
            name="ck_sop_todo_resolution_path",
        ),
        Index(
            "ux_sop_todo_step_live",
            "step_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_sop_todo_assignee_status", "assignee_employee_id", "status"),
    )


class NotificationLog(OrgSiteMixin, Base):
    """通知桩的落库日志，同时充当 outbox：发送失败记为 failed，不阻塞派发。"""

    __tablename__ = "notification_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    todo_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sop_todo.id", name="fk_notification_todo", ondelete="CASCADE"),
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="stub")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('sent', 'failed', 'pending')", name="ck_notification_status"
        ),
        Index("ix_notification_todo", "todo_id"),
    )
