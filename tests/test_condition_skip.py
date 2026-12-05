"""验收 4：condition 不满足的步骤生成 skipped 待办且原因正确。"""

from __future__ import annotations

from app.models import SKIP_REASON_CONDITION
from tests.helpers import make_instance, step, todo_by_no

GOLD_ONLY = {"field": "object.facts.member_level", "op": "eq", "value": "gold"}


def test_condition_false_creates_skipped_todo_with_reason(dispatcher, factory, notifier):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={"member_level": "silver"})
    instance = make_instance(
        dispatcher, factory, company, [step(1, "金卡专属权益", condition=GOLD_ONLY)]
    )

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.status == "skipped"
    assert todo.skip_reason == SKIP_REASON_CONDITION
    assert todo.assignee_employee_id is None
    assert todo.resolution_path is None
    assert todo.unassigned_fallback is False
    assert notifier.sent == []


def test_condition_true_creates_normal_pending_todo(dispatcher, factory, notifier):
    member = factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={"member_level": "gold"})
    instance = make_instance(
        dispatcher, factory, company, [step(1, "金卡专属权益", condition=GOLD_ONLY)]
    )

    result = dispatcher.dispatch(instance.id)

    todo = result.created[0]
    assert todo.status == "pending"
    assert todo.assignee_employee_id == member.id
    assert todo.skip_reason is None
    assert len(notifier.sent) == 1


def test_skipped_step_is_terminal_for_dependents(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={"member_level": "silver"})
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [
            step(1, "金卡权益", condition=GOLD_ONLY),
            step(2, "金卡回访", depends_on=[1]),
        ],
    )

    first = dispatcher.dispatch(instance.id)

    # 同一次派发内，1 被判为 skipped 就是终态，2 可以直接生成（不再等下一次派发）
    assert [(todo.step_no, todo.status) for todo in first.created] == [
        (1, "skipped"),
        (2, "pending"),
    ]
    assert first.deferred == []
    todos = todo_by_no(dispatcher.session, instance.id)
    assert todos[1].skip_reason == SKIP_REASON_CONDITION
    assert todos[2].assignee_employee_id is not None


def test_compound_condition_all_and_any(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(
        facts={"member_level": "gold", "industry": "manufacturing", "employees": 120}
    )
    condition = {
        "all": [
            {"field": "object.facts.member_level", "op": "in", "value": ["gold", "platinum"]},
            {
                "any": [
                    {"field": "object.facts.employees", "op": "gte", "value": 100},
                    {"field": "object.facts.industry", "op": "eq", "value": "finance"},
                ]
            },
        ]
    }
    instance = make_instance(
        dispatcher, factory, company, [step(1, "重点企业走访", condition=condition)]
    )

    todo = dispatcher.dispatch(instance.id).created[0]

    assert todo.status == "pending"


def test_condition_on_owner_role_and_not_operator(dispatcher, factory):
    owner = factory.employee("招商负责人", "leasing_manager")
    factory.employee("会员经理", "membership_manager")
    company = factory.company(owner=owner)
    condition = {
        "not": {"field": "object.owner_role_code", "op": "eq", "value": "membership_manager"}
    }
    instance = make_instance(dispatcher, factory, company, [step(1, "招商转介", condition=condition)])

    todo = dispatcher.dispatch(instance.id).created[0]

    assert todo.status == "pending"


def test_missing_fact_is_treated_as_not_satisfied(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={})
    instance = make_instance(
        dispatcher, factory, company, [step(1, "缺失字段", condition=GOLD_ONLY)]
    )

    todo = dispatcher.dispatch(instance.id).created[0]

    assert todo.status == "skipped"
    assert todo.skip_reason == SKIP_REASON_CONDITION


def test_condition_is_evaluated_per_step_not_globally(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={"member_level": "silver"})
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [
            step(1, "金卡权益", condition=GOLD_ONLY),
            step(2, "普通权益"),
        ],
    )

    result = dispatcher.dispatch(instance.id)
    states = {todo.step_no: todo.status for todo in result.created}

    assert states == {1: "skipped", 2: "pending"}
