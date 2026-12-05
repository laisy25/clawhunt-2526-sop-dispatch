"""验收 5：连续派发 10 个待办时同岗位成员的待办数差不超过 1。"""

from __future__ import annotations

from tests.helpers import make_instance, open_counts, step


def _counts_for(session, employees):
    return open_counts(session, [employee.id for employee in employees])


def test_ten_todos_across_three_members_stay_within_one(dispatcher, factory):
    members = [factory.employee(f"会员经理{index}", "membership_manager") for index in range(3)]
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(number, f"连续待办 {number}") for number in range(1, 11)],
    )

    dispatcher.dispatch(instance.id)

    counts = _counts_for(dispatcher.session, members)
    assert sum(counts.values()) == 10
    assert max(counts.values()) - min(counts.values()) <= 1
    assert sorted(counts.values()) == [3, 3, 4]


def test_ten_todos_across_two_members_are_even(dispatcher, factory):
    members = [factory.employee(f"双人成员{index}", "membership_manager") for index in range(2)]
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(number, f"连续待办 {number}") for number in range(1, 11)],
    )

    dispatcher.dispatch(instance.id)

    counts = _counts_for(dispatcher.session, members)
    assert sorted(counts.values()) == [5, 5]


def test_ten_todos_across_four_members_stay_within_one(dispatcher, factory):
    members = [factory.employee(f"四人成员{index}", "membership_manager") for index in range(4)]
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(number, f"连续待办 {number}") for number in range(1, 11)],
    )

    dispatcher.dispatch(instance.id)

    counts = _counts_for(dispatcher.session, members)
    assert sorted(counts.values()) == [2, 2, 3, 3]


def test_fairness_holds_across_instances(dispatcher, factory):
    members = [factory.employee(f"跨实例成员{index}", "membership_manager") for index in range(3)]
    company = factory.company()
    for index in range(5):
        instance = make_instance(
            dispatcher,
            factory,
            company,
            [step(1, f"实例{index}-A"), step(2, f"实例{index}-B")],
            template_code=f"template_{index}",
        )
        dispatcher.dispatch(instance.id)

    counts = _counts_for(dispatcher.session, members)
    assert sum(counts.values()) == 10
    assert max(counts.values()) - min(counts.values()) <= 1


def test_inactive_member_does_not_absorb_share(dispatcher, factory):
    active = [factory.employee(f"在岗成员{index}", "membership_manager") for index in range(2)]
    inactive = factory.employee("请假成员", "membership_manager", "on_leave")
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(number, f"连续待办 {number}") for number in range(1, 11)],
    )

    dispatcher.dispatch(instance.id)

    assert open_counts(dispatcher.session, [inactive.id])[inactive.id] == 0
    counts = _counts_for(dispatcher.session, active)
    assert sorted(counts.values()) == [5, 5]


def test_members_of_other_site_are_not_used(dispatcher, factory, other_site_id):
    local = factory.employee("本会所成员", "membership_manager")
    remote = factory.employee("其他会所成员", "membership_manager", site_id=other_site_id)
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(number, f"连续待办 {number}") for number in range(1, 11)],
    )

    dispatcher.dispatch(instance.id)

    counts = open_counts(dispatcher.session, [local.id, remote.id])
    assert counts[local.id] == 10
    assert counts[remote.id] == 0


def test_fairness_uses_open_todos_and_ignores_completed(dispatcher, factory):
    members = [factory.employee(f"清账成员{index}", "membership_manager") for index in range(2)]
    company = factory.company()
    instance = make_instance(
        dispatcher, factory, company, [step(1, "A"), step(2, "B"), step(3, "C")]
    )
    dispatcher.dispatch(instance.id)
    assert sorted(_counts_for(dispatcher.session, members).values()) == [1, 2]

    # 完成的待办不计入「进行中」，把 2 条的那位清空后他应重新被优先派单
    from app.models import SopTodo

    todos = (
        dispatcher.session.query(SopTodo)
        .filter(SopTodo.instance_id == instance.id, SopTodo.deleted_at.is_(None))
        .order_by(SopTodo.step_no)
        .all()
    )
    busiest = max(members, key=lambda member: open_counts(dispatcher.session, [member.id])[member.id])
    for todo in todos:
        if todo.assignee_employee_id == busiest.id:
            todo.status = "done"
    dispatcher.session.commit()

    next_instance = make_instance(
        dispatcher, factory, company, [step(1, "D")], template_code="template_next"
    )
    todo = dispatcher.dispatch(next_instance.id).created[0]

    assert todo.assignee_employee_id == busiest.id
