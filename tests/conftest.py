"""测试基座：真实 PostgreSQL 16 + Alembic 建表 + 通知桩。

不用 SQLite：本单用了 JSONB、部分唯一索引（一个步骤只允许一条活动待办）、
`FOR UPDATE` 行锁与 advisory lock，SQLite 上跑绿说明不了问题。
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]

TEST_DATABASE_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()
if not TEST_DATABASE_URL:
    raise RuntimeError(
        "测试需要真实 PostgreSQL：请设置 TEST_DATABASE_URL="
        "postgresql+psycopg://postgres@127.0.0.1:5437/sop_dispatch_test"
    )
os.environ["SOP_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.pop("SOP_NOTIFY_WEBHOOK_URL", None)


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(TEST_DATABASE_URL, pool_pre_ping=True, future=True)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@pytest.fixture(autouse=True)
def clean_database(engine):
    from app.models import Base

    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def session(session_factory) -> Session:
    with session_factory() as db:
        yield db


@pytest.fixture
def org_id() -> uuid.UUID:
    return uuid.UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def site_id() -> uuid.UUID:
    return uuid.UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture
def other_site_id() -> uuid.UUID:
    return uuid.UUID("33333333-3333-4333-8333-333333333333")


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 6, 9, 30, tzinfo=timezone.utc)


class Factory:
    """测试数据构造器：只用虚构姓名与岗位。"""

    def __init__(self, session: Session, org_id: uuid.UUID, site_id: uuid.UUID) -> None:
        self.session = session
        self.org_id = org_id
        self.site_id = site_id

    def employee(
        self,
        name: str = "测试员工",
        role_code: str = "membership_manager",
        status: str = "active",
        *,
        site_id: uuid.UUID | None = None,
        org_id: uuid.UUID | None = None,
        commit: bool = True,
    ):
        from app.models import Employee

        employee = Employee(
            org_id=org_id or self.org_id,
            site_id=site_id or self.site_id,
            name=name,
            role_code=role_code,
            employment_status=status,
        )
        self.session.add(employee)
        self.session.flush()
        if commit:
            self.session.commit()
        return employee

    def company(
        self,
        name: str = "示例会员企业",
        *,
        owner=None,
        facts: dict | None = None,
        site_id: uuid.UUID | None = None,
    ):
        from app.models import MemberCompany

        company = MemberCompany(
            org_id=self.org_id,
            site_id=site_id or self.site_id,
            name=name,
            owner_employee_id=owner.id if owner is not None else None,
            facts=facts or {},
        )
        self.session.add(company)
        self.session.commit()
        return company


@pytest.fixture
def factory(session, org_id, site_id) -> Factory:
    return Factory(session, org_id, site_id)


@pytest.fixture
def notifier():
    from app.domain.notification import InMemoryNotificationSink

    return InMemoryNotificationSink()


@pytest.fixture
def dispatcher(session, notifier):
    from app.domain.dispatcher import Dispatcher

    return Dispatcher(session, notifier)


@pytest.fixture
def client(notifier):
    from fastapi.testclient import TestClient

    from app.api import deps
    from app.main import app

    app.dependency_overrides[deps.get_notifier] = lambda: notifier
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(deps.get_notifier, None)
