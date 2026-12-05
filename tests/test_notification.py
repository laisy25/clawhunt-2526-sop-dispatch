"""通知接口桩：派发后调用、失败不阻塞、跳过不通知。"""

from __future__ import annotations

from sqlalchemy import select

from app.config import Settings
from app.domain.notification import (
    HttpNotificationSink,
    InMemoryNotificationSink,
    LocalLogSink,
    build_sink,
)
from app.models import NotificationLog
from tests.helpers import make_instance, step


def test_each_created_todo_triggers_one_notification(dispatcher, factory, notifier):
    member = factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "首次接待"), step(2, "建档")])

    dispatcher.dispatch(instance.id)

    assert len(notifier.sent) == 2
    payload = notifier.sent[0]
    assert payload["channel"] == "stub"
    assert payload["template"] == "sop_todo_assigned"
    assert payload["assignee_employee_id"] == str(member.id)
    assert payload["assignee_name"] == "会员经理"
    assert payload["todo_id"]
    assert payload["step_no"] == 1


def test_notification_log_is_persisted(dispatcher, factory):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "首次接待")])

    dispatcher.dispatch(instance.id)

    logs = list(dispatcher.session.execute(select(NotificationLog)).scalars())
    assert len(logs) == 1
    log = logs[0]
    assert log.channel == "stub"
    assert log.status == "sent"
    assert log.attempts == 1
    assert log.payload["step_no"] == 1


def test_notification_failure_does_not_block_dispatch(dispatcher, factory):
    dispatcher.notifier = InMemoryNotificationSink(fail_on_titles={"会员回访"})
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    instance = make_instance(dispatcher, factory, company, [step(1, "会员回访")])

    result = dispatcher.dispatch(instance.id)

    assert len(result.created) == 1
    assert result.created[0].status == "pending"
    log = dispatcher.session.execute(select(NotificationLog)).scalar_one()
    assert log.status == "failed"
    assert "synthetic" in (log.error or "")


def test_skipped_todos_do_not_trigger_notification(dispatcher, factory, notifier):
    factory.employee("会员经理", "membership_manager")
    company = factory.company(facts={"member_level": "silver"})
    instance = make_instance(
        dispatcher,
        factory,
        company,
        [step(1, "金卡权益", condition={"field": "object.facts.member_level", "op": "eq", "value": "gold"})],
    )

    dispatcher.dispatch(instance.id)

    assert notifier.sent == []
    assert dispatcher.session.execute(select(NotificationLog)).first() is None


def test_build_sink_without_url_stays_local():
    settings = Settings(
        database_url="postgresql+psycopg://postgres@127.0.0.1:5437/x",
        notify_webhook_url=None,
        notify_timeout_seconds=3.0,
        dispatch_lock_timeout_ms=3000,
        timezone_name="Asia/Shanghai",
    )
    assert isinstance(build_sink(settings), LocalLogSink)


def test_build_sink_with_url_uses_http_stub():
    settings = Settings(
        database_url="postgresql+psycopg://postgres@127.0.0.1:5437/x",
        notify_webhook_url="http://127.0.0.1:9999/notify",
        notify_timeout_seconds=1.5,
        dispatch_lock_timeout_ms=3000,
        timezone_name="Asia/Shanghai",
    )
    sink = build_sink(settings)
    assert isinstance(sink, HttpNotificationSink)
    assert sink.timeout_seconds == 1.5
