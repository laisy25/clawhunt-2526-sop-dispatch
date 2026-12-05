"""迁移体检：表、软删除列、部分唯一索引与检查约束都必须真的落在库上。"""

from __future__ import annotations

from sqlalchemy import text

REQUIRED_TABLES = {
    "employee",
    "member_company",
    "sop_instance",
    "sop_step",
    "sop_todo",
    "notification_log",
}


def _all(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).all()


def _scalar(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def test_all_tables_exist(engine):
    rows = _all(
        engine,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
    )
    names = {row[0] for row in rows}
    assert REQUIRED_TABLES <= names
    assert "alembic_version" in names


def test_business_tables_have_standard_columns(engine):
    for table in REQUIRED_TABLES:
        rows = _all(
            engine,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table",
            table=table,
        )
        columns = {row[0] for row in rows}
        expected = {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"}
        assert expected <= columns, f"{table} 缺列: {expected - columns}"


def test_partial_unique_index_on_todo_step(engine):
    row = _scalar(
        engine,
        "SELECT indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' AND indexname = 'ux_sop_todo_step_live'",
    )
    assert "unique" in row.lower()
    assert "deleted_at is null" in row.lower()


def test_partial_unique_index_on_step_no(engine):
    row = _scalar(
        engine,
        "SELECT indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' AND indexname = 'ux_sop_step_instance_no_live'",
    )
    assert "unique" in row.lower()
    assert "deleted_at is null" in row.lower()


def test_check_constraints_present(engine):
    rows = _all(
        engine,
        "SELECT conname FROM pg_constraint "
        "WHERE conname IN ('ck_employee_employment_status', 'ck_sop_todo_status', "
        "'ck_sop_todo_resolution_path', 'ck_notification_status')",
    )
    names = {row[0] for row in rows}
    assert names == {
        "ck_employee_employment_status",
        "ck_sop_todo_status",
        "ck_sop_todo_resolution_path",
        "ck_notification_status",
    }


def test_alembic_head_is_0001(engine):
    assert _scalar(engine, "SELECT version_num FROM alembic_version") == "0001"


def test_role_status_index_exists(engine):
    row = _scalar(
        engine,
        "SELECT indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' AND indexname = 'ix_employee_site_role_status'",
    )
    assert "role_code" in row
    assert "employment_status" in row
