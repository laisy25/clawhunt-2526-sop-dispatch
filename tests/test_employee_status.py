"""验收 2：已停用、离职中、请假中的员工不会被派发。"""

from __future__ import annotations

import pytest

from app.models import INACTIVE_EMPLOYMENT_STATUSES
from tests.helpers import make_instance, step, todo_by_no


@pytest.mark.parametrize("status", INACTIVE_EMPLOYMENT_STATUSES)
def test_inactive_members_never_appear_as_rotation_candidates(dispatcher, factory, status):
    inactive = factory.employee(f"不可派发-{status}", "membership_manager", status)
    active = factory.employee("可派发成员", "membership_manager")
    company = factory.company()
    instance = make_instance(
        dispatcher, factory, company, [step(1, "会员回访"), step(2, "资料补全")]
    )

    result = dispatcher.dispatch(instance.id)

    assigned = {todo.assignee_employee_id for todo in result.created}
    assert inactive.id not in assigned
    assert assigned == {active.id}


@pytest.mark.parametrize("status", INACTIVE_EMPLOYMENT_STATUSES)
def test_fixed_assignee_in_inactive_status_is_not_used(dispatcher, factory, status):
    fixed = factory.employee(f"固定人-{status}", "membership_manager", status)
    fallback = factory.employee("岗位同事", "membership_manager")
    company = factory.company()
    instance = make_instance(
        dispatcher, factory, company, [step(1, "首次接待", fixed_assignee_id=fixed.id)]
    )

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == fallback.id
    assert todo.resolution_path == 3
    assert f"fixed_assignee_not_active:{status}" in [
        item["reason"] for item in todo.resolution_trace
    ]


@pytest.mark.parametrize("status", INACTIVE_EMPLOYMENT_STATUSES)
def test_business_owner_in_inactive_status_is_not_used(dispatcher, factory, status):
    owner = factory.employee(f"负责人-{status}", "membership_manager", status)
    member = factory.employee("在岗会员经理", "membership_manager")
    company = factory.company(owner=owner)
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == member.id
    assert todo.resolution_path == 3
    assert f"owner_not_active:{status}" in [item["reason"] for item in todo.resolution_trace]


def test_only_inactive_role_members_fall_back_to_site_manager(dispatcher, factory):
    factory.employee("停用甲", "membership_manager", "disabled")
    factory.employee("离职乙", "membership_manager", "leaving")
    factory.employee("请假丙", "membership_manager", "on_leave")
    manager = factory.employee("会所主管", "site_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == manager.id
    assert todo.resolution_path == 4
    assert todo.unassigned_fallback is True


def test_inactive_site_manager_is_not_fallback(dispatcher, factory):
    factory.employee("请假主管", "site_manager", "on_leave")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id is None
    assert todo.unassigned_fallback is True
    assert todo.resolution_trace[-1]["reason"] == "no_site_manager"


def test_inactive_member_does_not_get_todo_after_ten_dispatches(dispatcher, factory):
    disabled = factory.employee("停用固定人", "membership_manager", "disabled")
    active = factory.employee("在岗成员", "membership_manager")
    company = factory.company()
    steps = [step(number, f"连续待办 {number}") for number in range(1, 11)]
    instance = make_instance(dispatcher, factory, company, steps)

    dispatcher.dispatch(instance.id)

    todos = todo_by_no(dispatcher.session, instance.id)
    assert len(todos) == 10
    assert all(todo.assignee_employee_id == active.id for todo in todos.values())
    assert all(todo.assignee_employee_id != disabled.id for todo in todos.values())
