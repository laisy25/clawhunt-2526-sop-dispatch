"""验收 1：四种解析路径各有测试并命中预期执行人。"""

from __future__ import annotations

from tests.helpers import make_instance, step


def test_path1_fixed_assignee_wins_over_owner(dispatcher, factory):
    fixed = factory.employee("固定执行人甲", "membership_manager")
    owner = factory.employee("企业负责人乙", "membership_manager")
    company = factory.company(owner=owner)
    instance = make_instance(
        dispatcher, factory, company, [step(1, "首次接待", fixed_assignee_id=fixed.id)]
    )

    result = dispatcher.dispatch(instance.id)

    assert len(result.created) == 1
    todo = result.created[0]
    assert todo.assignee_employee_id == fixed.id
    assert todo.resolution_path == 1
    assert todo.unassigned_fallback is False
    assert todo.resolution_trace[0]["reason"] == "fixed_assignee"


def test_path2_business_owner_with_matching_role(dispatcher, factory):
    owner = factory.employee("负责会员经理丙", "membership_manager")
    company = factory.company(owner=owner)
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == owner.id
    assert todo.resolution_path == 2
    assert todo.unassigned_fallback is False
    assert todo.resolution_trace[-1]["reason"] == "business_owner"


def test_path2_skipped_when_owner_role_mismatch(dispatcher, factory):
    owner = factory.employee("招商负责人丁", "leasing_manager")
    member = factory.employee("会员经理戊", "membership_manager")
    company = factory.company(owner=owner)
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == member.id
    assert todo.resolution_path == 3
    reasons = [item["reason"] for item in todo.resolution_trace]
    assert any(reason.startswith("owner_role_mismatch") for reason in reasons)


def test_path3_least_busy_member_in_same_site(dispatcher, factory):
    factory.employee("忙碌成员己", "membership_manager")
    idle = factory.employee("空闲成员庚", "membership_manager")
    company = factory.company()

    # 两条单步实例依次派给两个人，并把其中一条改成进行中，
    # 这样两人待办数是 1:0，下一次必须派给 0 的那个人（路径 3）。
    first = make_instance(dispatcher, factory, company, [step(1, "既有待办 A")])
    second = make_instance(dispatcher, factory, company, [step(1, "既有待办 B")])
    first_todo = dispatcher.dispatch(first.id).created[0]
    second_todo = dispatcher.dispatch(second.id).created[0]
    assert first_todo.assignee_employee_id != second_todo.assignee_employee_id
    # 把第一条做完：它的执行人回到 0 条进行中，下一次必须派回给他
    first_todo.status = "done"
    dispatcher.session.commit()

    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])
    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == first_todo.assignee_employee_id
    assert todo.resolution_path == 3
    assert todo.unassigned_fallback is False


def test_path4_site_manager_fallback(dispatcher, factory):
    manager = factory.employee("会所主管辛", "site_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == manager.id
    assert todo.resolution_path == 4
    assert todo.unassigned_fallback is True
    assert todo.resolution_trace[-1]["reason"] == "site_manager_fallback"


def test_path4_without_any_site_manager_creates_unassigned_todo(dispatcher, factory):
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id is None
    assert todo.resolution_path == 4
    assert todo.unassigned_fallback is True
    assert todo.status == "pending"
    assert todo.resolution_trace[-1]["reason"] == "no_site_manager"


def test_fixed_assignee_inactive_falls_through_to_rotation(dispatcher, factory):
    on_leave_fixed = factory.employee("请假固定人壬", "membership_manager", "on_leave")
    member = factory.employee("在岗成员癸", "membership_manager")
    company = factory.company()
    instance = make_instance(
        dispatcher, factory, company, [step(1, "首次接待", fixed_assignee_id=on_leave_fixed.id)]
    )

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.assignee_employee_id == member.id
    assert todo.resolution_path == 3
    reasons = [item["reason"] for item in todo.resolution_trace]
    assert "fixed_assignee_not_active:on_leave" in reasons
