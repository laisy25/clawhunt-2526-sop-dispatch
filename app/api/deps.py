"""HTTP 依赖装配：会话、通知桩、派发服务。"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session_factory
from app.domain.dispatcher import Dispatcher
from app.domain.notification import NotificationSink, build_sink


def get_session() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@lru_cache(maxsize=1)
def _default_notifier() -> NotificationSink:
    return build_sink(get_settings())


def get_notifier() -> NotificationSink:
    return _default_notifier()


def get_dispatcher(
    session: Session = Depends(get_session),
    notifier: NotificationSink = Depends(get_notifier),
) -> Dispatcher:
    return Dispatcher(session, notifier)


def get_runtime_settings() -> Settings:
    return get_settings()
