"""幂等与唯一约束：重复派发不重复建单，并发下由部分唯一索引兜底。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import SopTodo, utcnow
from tests.helpers import make_instance, step, todo_by_no


def test_second_dispatch_reuses_existing_todos(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "A"), step(2, "B")])

    first = dispatcher.dispatch(instance.id)
    second = dispatcher.dispatch(instance.id)

    assert len(first.created) == 2
    assert second.created == []
    assert len(second.reused) == 2
    assert len(todo_by_no(dispatcher.session, instance.id)) == 2


def test_new_dispatcher_session_sees_committed_todos(session_factory, factory):
    from app.domain.dispatcher import Dispatcher
    from app.domain.notification import InMemoryNotificationSink

    session_one = session_factory()
    try:
        dispatcher = Dispatcher(session_one, InMemoryNotificationSink())
        factory.session = session_one
        factory.employee("会员经理", "membership_manager")
        company = factory.company()
        instance = make_instance(dispatcher, factory, company, [step(1, "A")])
        dispatcher.dispatch(instance.id)
        instance_id = instance.id
    finally:
        session_one.close()

    with session_factory() as session_two:
        other = Dispatcher(session_two, InMemoryNotificationSink())
        result = other.dispatch(instance_id)
        assert result.created == []
        assert len(result.reused) == 1


def test_duplicate_live_todo_is_rejected_by_unique_index(dispatcher, factory):
    member = factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "A")])
    todo = dispatcher.dispatch(instance.id).created[0]

    duplicate = SopTodo(
        org_id=member.org_id,
        site_id=member.site_id,
        instance_id=instance.id,
        step_id=todo.step_id,
        step_no=1,
        title="重复待办",
        assignee_employee_id=member.id,
        status="pending",
        resolution_path=1,
        unassigned_fallback=False,
        resolution_trace=[],
    )
    dispatcher.session.add(duplicate)
    with pytest.raises(IntegrityError):
        dispatcher.session.flush()
    dispatcher.session.rollback()

    assert len(todo_by_no(dispatcher.session, instance.id)) == 1


def test_soft_deleted_todo_can_be_recreated(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "A")])
    first = dispatcher.dispatch(instance.id).created[0]
    first.deleted_at = utcnow()
    dispatcher.session.commit()

    second = dispatcher.dispatch(instance.id)

    assert len(second.created) == 1
    assert second.created[0].id != first.id
    assert len(todo_by_no(dispatcher.session, instance.id)) == 1


def test_completed_todo_is_not_recreated(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "A")])
    todo = dispatcher.dispatch(instance.id).created[0]
    dispatcher.complete_todo(todo.id)

    result = dispatcher.dispatch(instance.id)

    assert result.created == []
    assert result.reused[0].status == "done"


def test_unknown_instance_raises_not_found(dispatcher):
    from app.errors import NotFoundError

    with pytest.raises(NotFoundError):
        dispatcher.dispatch(uuid.uuid4())


def test_completed_instance_cannot_dispatch(dispatcher, factory):
    from app.errors import ConflictError

    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "A")])
    dispatcher.dispatch(instance.id)
    instance.status = "completed"
    dispatcher.session.commit()

    with pytest.raises(ConflictError):
        dispatcher.dispatch(instance.id)
