"""验收 3：第 3 步只在第 1、2 步都完成或跳过后才生成待办。"""

from __future__ import annotations

import pytest

from app.errors import ValidationError
from tests.helpers import make_instance, step, todo_by_no


class Scenario:
    """1、2 无依赖，3 依赖 [1,2]，4 依赖 [3]。"""

    def __init__(self, dispatcher, factory):
        self.dispatcher = dispatcher
        self.factory = factory
        self.member = factory.employee("会员经理", "membership_manager")
        self.company = factory.company()
        self.instance = make_instance(
            dispatcher,
            factory,
            self.company,
            [
                step(1, "建档"),
                step(2, "首次拜访"),
                step(3, "方案确认", depends_on=[1, 2]),
                step(4, "签约", depends_on=[3]),
            ],
        )

    def dispatch(self):
        return self.dispatcher.dispatch(self.instance.id)

    def todos(self):
        return todo_by_no(self.dispatcher.session, self.instance.id)


def test_step3_not_created_before_both_dependencies(dispatcher, factory):
    scenario = Scenario(dispatcher, factory)

    result = scenario.dispatch()

    created_numbers = sorted(todo.step_no for todo in result.created)
    assert created_numbers == [1, 2]
    assert scenario.todos().keys() == {1, 2}
    deferred = {item["step_no"]: item for item in result.deferred}
    assert deferred[3]["reason"] == "dependency_pending"
    assert deferred[3]["waiting_for"] == [1, 2]


def test_step3_still_blocked_after_only_first_done(dispatcher, factory):
    scenario = Scenario(dispatcher, factory)
    scenario.dispatch()
    dispatcher.complete_todo(scenario.todos()[1].id)

    result = scenario.dispatch()

    assert result.created == []
    assert 3 not in scenario.todos()
    deferred = {item["step_no"]: item for item in result.deferred}
    assert deferred[3]["waiting_for"] == [2]


def test_step3_created_after_dependencies_done(dispatcher, factory):
    scenario = Scenario(dispatcher, factory)
    scenario.dispatch()
    dispatcher.complete_todo(scenario.todos()[1].id)
    dispatcher.complete_todo(scenario.todos()[2].id)

    result = scenario.dispatch()

    assert [todo.step_no for todo in result.created] == [3]
    assert scenario.todos()[3].status == "pending"
    # 4 依赖 3，此时 3 尚未完成，仍应被挡
    assert 4 not in scenario.todos()


def test_skipped_dependency_also_unblocks(dispatcher, factory):
    scenario = Scenario(dispatcher, factory)
    scenario.dispatch()
    dispatcher.complete_todo(scenario.todos()[1].id)
    dispatcher.skip_todo(scenario.todos()[2].id, "企业暂不安排拜访")

    result = scenario.dispatch()

    assert [todo.step_no for todo in result.created] == [3]
    assert scenario.todos()[2].status == "skipped"


def test_full_chain_after_sequential_completion(dispatcher, factory):
    scenario = Scenario(dispatcher, factory)
    scenario.dispatch()
    dispatcher.complete_todo(scenario.todos()[1].id)
    dispatcher.complete_todo(scenario.todos()[2].id)
    scenario.dispatch()
    dispatcher.complete_todo(scenario.todos()[3].id)

    result = scenario.dispatch()

    assert [todo.step_no for todo in result.created] == [4]
    assert scenario.todos()[4].status == "pending"


def test_independent_steps_in_same_stage_are_created_together(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(1, "并行 A"), step(2, "并行 B"), step(3, "并行 C")],
    )

    result = dispatcher.dispatch(instance.id)

    assert sorted(todo.step_no for todo in result.created) == [1, 2, 3]
    assert result.deferred == []


def test_unknown_dependency_rejected_at_creation(dispatcher, factory):
    company = factory.company()
    with pytest.raises(ValidationError):
        make_instance(dispatcher, factory, company, [step(1, "A", depends_on=[99])])


def test_self_dependency_rejected(dispatcher, factory):
    company = factory.company()
    with pytest.raises(ValidationError):
        make_instance(dispatcher, factory, company, [step(1, "A", depends_on=[1])])


def test_cycle_rejected(dispatcher, factory):
    company = factory.company()
    with pytest.raises(ValidationError):
        make_instance(
            dispatcher,
            factory,
            company,
            [step(1, "A", depends_on=[2]), step(2, "B", depends_on=[1])],
        )


def test_duplicate_step_no_rejected(dispatcher, factory):
    company = factory.company()
    with pytest.raises(ValidationError):
        make_instance(dispatcher, factory, company, [step(1, "A"), step(1, "B")])


def test_empty_steps_rejected(dispatcher, factory):
    company = factory.company()
    with pytest.raises(ValidationError):
        make_instance(dispatcher, factory, company, [])
