"""执行人解析器：四段顺序解析 + 在岗状态过滤。

顺序（任何一步命中即返回，未命中写一条 trace 供审计）：
  ① 步骤配置的固定执行人（仍须在岗；不在岗则继续往下，不能把待办派给请假的人）
  ② 业务对象负责人，且其岗位与步骤 exec_role 一致
  ③ 本会所该岗位成员中「进行中待办最少」者；同分按最久未接单人轮转
  ④ 会所主管，并标记 unassigned_fallback

跳过已停用（disabled）、离职中（leaving）、请假中（on_leave）的员工：
这些状态的人既不会成为候选人，也不会因为「固定执行人」配置而绕过检查。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session

from app.models import (
    ACTIVE_EMPLOYMENT_STATUS,
    OPEN_TODO_STATUSES,
    RESOLUTION_FIXED,
    RESOLUTION_OWNER,
    RESOLUTION_ROTATION,
    RESOLUTION_SITE_MANAGER,
    Employee,
    MemberCompany,
    SopStep,
    SopTodo,
)

SITE_MANAGER_ROLE = "site_manager"


@dataclass(frozen=True)
class Resolution:
    employee_id: uuid.UUID | None
    path: int
    unassigned_fallback: bool
    trace: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def assigned(self) -> bool:
        return self.employee_id is not None


def _trace(path: int, outcome: str, employee: Employee | None, reason: str) -> dict[str, Any]:
    return {
        "path": path,
        "outcome": outcome,
        "employee_id": str(employee.id) if employee is not None else None,
        "reason": reason,
    }


class ExecutorResolver:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------ 基础查询
    def _get_employee(self, employee_id: uuid.UUID, org_id: uuid.UUID) -> Employee | None:
        return self.session.execute(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.org_id == org_id,
                Employee.deleted_at.is_(None),
            )
        ).scalar_one_or_none()

    def _is_eligible(self, employee: Employee | None) -> bool:
        return (
            employee is not None
            and employee.deleted_at is None
            and employee.employment_status == ACTIVE_EMPLOYMENT_STATUS
        )

    def pending_counts(self, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not employee_ids:
            return {}
        rows = self.session.execute(
            select(SopTodo.assignee_employee_id, func.count(SopTodo.id))
            .where(
                SopTodo.assignee_employee_id.in_(employee_ids),
                SopTodo.status.in_(OPEN_TODO_STATUSES),
                SopTodo.deleted_at.is_(None),
            )
            .group_by(SopTodo.assignee_employee_id)
        ).all()
        return {row[0]: int(row[1]) for row in rows}

    def _last_assigned(self, employee_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
        if not employee_ids:
            return {}
        rows = self.session.execute(
            select(SopTodo.assignee_employee_id, func.max(SopTodo.created_at))
            .where(
                SopTodo.assignee_employee_id.in_(employee_ids),
                SopTodo.deleted_at.is_(None),
            )
            .group_by(SopTodo.assignee_employee_id)
        ).all()
        return {row[0]: row[1] for row in rows if row[0] is not None}

    def _lock_site_role_candidates(
        self, site_id: uuid.UUID, role_code: str, org_id: uuid.UUID
    ) -> list[Employee]:
        """锁住本会所该岗位的在岗成员，保证并发派发时「最少待办」判定不会互相踩。"""
        # 跨实例并发（不同 SOP 同时派给同一岗位）需要一把岗位级的锁；
        # 同一实例内部由派发服务持实例行锁，两层锁顺序固定，不会死锁。
        self.session.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtext(cast(:key AS text))::bigint)"
            ),
            {"key": f"sop-dispatch:{site_id}:{role_code}"},
        )
        return list(
            self.session.execute(
                select(Employee)
                .where(
                    Employee.org_id == org_id,
                    Employee.site_id == site_id,
                    Employee.role_code == role_code,
                    Employee.employment_status == ACTIVE_EMPLOYMENT_STATUS,
                    Employee.deleted_at.is_(None),
                )
                .order_by(Employee.id)
                .with_for_update()
            )
            .scalars()
            .all()
        )

    def _pick_least_busy(self, candidates: list[Employee]) -> Employee | None:
        if not candidates:
            return None
        ids = [employee.id for employee in candidates]
        counts = self.pending_counts(ids)
        last = self._last_assigned(ids)
        floor = datetime.min.replace(tzinfo=timezone.utc)

        def sort_key(employee: Employee) -> tuple[int, datetime, str]:
            # 先比进行中待办数（公平性的硬指标），再比最久未接单，最后用 id 兜底保证确定性
            return (counts.get(employee.id, 0), last.get(employee.id, floor), str(employee.id))

        return sorted(candidates, key=sort_key)[0]

    # ------------------------------------------------------------------ 主流程
    def resolve(
        self, step: SopStep, business_object: MemberCompany | None = None
    ) -> Resolution:
        trace: list[dict[str, Any]] = []

        # ① 固定执行人
        if step.fixed_assignee_id is not None:
            fixed = self._get_employee(step.fixed_assignee_id, step.org_id)
            if fixed is None:
                trace.append(_trace(RESOLUTION_FIXED, "skipped", None, "fixed_assignee_missing"))
            elif not self._is_eligible(fixed):
                trace.append(
                    _trace(
                        RESOLUTION_FIXED,
                        "skipped",
                        fixed,
                        f"fixed_assignee_not_active:{fixed.employment_status}",
                    )
                )
            elif fixed.site_id != step.site_id:
                # 固定执行人跨会所：S2-IAM 的数据范围另有规则，本单不擅自扩权，继续往下
                trace.append(
                    _trace(RESOLUTION_FIXED, "skipped", fixed, "fixed_assignee_other_site")
                )
            else:
                trace.append(_trace(RESOLUTION_FIXED, "accepted", fixed, "fixed_assignee"))
                return Resolution(fixed.id, RESOLUTION_FIXED, False, tuple(trace))

        # ② 业务对象负责人 + 岗位匹配
        if business_object is not None and business_object.owner_employee_id is not None:
            owner = self._get_employee(business_object.owner_employee_id, step.org_id)
            if owner is None:
                trace.append(_trace(RESOLUTION_OWNER, "skipped", None, "owner_missing"))
            elif not self._is_eligible(owner):
                trace.append(
                    _trace(
                        RESOLUTION_OWNER,
                        "skipped",
                        owner,
                        f"owner_not_active:{owner.employment_status}",
                    )
                )
            elif owner.role_code != step.exec_role:
                trace.append(
                    _trace(
                        RESOLUTION_OWNER,
                        "skipped",
                        owner,
                        f"owner_role_mismatch:{owner.role_code}!={step.exec_role}",
                    )
                )
            else:
                trace.append(_trace(RESOLUTION_OWNER, "accepted", owner, "business_owner"))
                return Resolution(owner.id, RESOLUTION_OWNER, False, tuple(trace))

        # ③ 本会所该岗位成员轮转
        candidates = self._lock_site_role_candidates(step.site_id, step.exec_role, step.org_id)
        picked = self._pick_least_busy(candidates)
        if picked is not None:
            trace.append(_trace(RESOLUTION_ROTATION, "accepted", picked, "least_busy_in_role"))
            return Resolution(picked.id, RESOLUTION_ROTATION, False, tuple(trace))
        trace.append(_trace(RESOLUTION_ROTATION, "skipped", None, "no_active_member_in_role"))

        # ④ 会所主管兜底
        managers = list(
            self.session.execute(
                select(Employee)
                .where(
                    Employee.org_id == step.org_id,
                    Employee.site_id == step.site_id,
                    Employee.role_code == SITE_MANAGER_ROLE,
                    Employee.employment_status == ACTIVE_EMPLOYMENT_STATUS,
                    Employee.deleted_at.is_(None),
                )
                .order_by(Employee.id)
                .with_for_update()
            )
            .scalars()
            .all()
        )
        manager = self._pick_least_busy(managers)
        if manager is None:
            trace.append(_trace(RESOLUTION_SITE_MANAGER, "skipped", None, "no_site_manager"))
            return Resolution(None, RESOLUTION_SITE_MANAGER, True, tuple(trace))
        trace.append(_trace(RESOLUTION_SITE_MANAGER, "accepted", manager, "site_manager_fallback"))
        return Resolution(manager.id, RESOLUTION_SITE_MANAGER, True, tuple(trace))
