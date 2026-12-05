"""HTTP 契约：创建实例、派发、查询、完成、跳过与错误映射。"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models import SopInstance


def _base_body(org_id, site_id, company_id, steps):
    return {
        "org_id": str(org_id),
        "site_id": str(site_id),
        "template_code": "member_onboarding",
        "object_type": "member_company",
        "object_id": str(company_id),
        "steps": steps,
    }


def _step(number, title=None, **overrides):
    data = {
        "step_no": number,
        "title": title or f"步骤 {number}",
        "exec_role": "membership_manager",
    }
    data.update(overrides)
    return data


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_create_dispatch_and_list(client, factory, org_id, site_id):
    member = factory.employee("会员经理", "membership_manager")
    company = factory.company()

    created = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, [_step(1, "首次接待")])
    )
    assert created.status_code == 201
    instance_id = created.json()["id"]

    dispatched = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch")
    assert dispatched.status_code == 200
    body = dispatched.json()
    assert len(body["created"]) == 1
    todo = body["created"][0]
    assert todo["assignee_employee_id"] == str(member.id)
    assert todo["resolution_path"] == 2 or todo["resolution_path"] == 3
    assert body["reused"] == []
    assert len(body["notifications"]) == 1
    assert body["notifications"][0]["status"] == "sent"

    listed = client.get(f"/api/v1/sop/instances/{instance_id}/todos")
    assert listed.status_code == 200
    assert [item["step_no"] for item in listed.json()] == [1]

    steps = client.get(f"/api/v1/sop/instances/{instance_id}/steps")
    assert steps.status_code == 200
    assert steps.json()[0]["exec_role"] == "membership_manager"

    single = client.get(f"/api/v1/sop/todos/{todo['id']}")
    assert single.status_code == 200
    assert single.json()["status"] == "pending"


def test_dependency_gate_over_http(client, factory, org_id, site_id):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    steps = [_step(1, "建档"), _step(2, "拜访"), _step(3, "方案", depends_on=[1, 2])]
    created = client.post("/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, steps))
    instance_id = created.json()["id"]

    first = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch").json()
    assert sorted(item["step_no"] for item in first["created"]) == [1, 2]
    assert first["deferred"][0]["waiting_for"] == [1, 2]

    for item in first["created"]:
        assert client.post(f"/api/v1/sop/todos/{item['id']}/complete").status_code == 200

    second = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch").json()
    assert [item["step_no"] for item in second["created"]] == [3]


def test_skip_over_http(client, factory, org_id, site_id):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    created = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, [_step(1, "拜访")])
    )
    instance_id = created.json()["id"]
    todo = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch").json()["created"][0]

    response = client.post(
        f"/api/v1/sop/todos/{todo['id']}/skip", json={"reason": "企业临时取消"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "skipped"
    assert response.json()["skip_reason"] == "企业临时取消"


def test_invalid_condition_returns_422(client, factory, org_id, site_id):
    company = factory.company()
    steps = [_step(1, "坏条件", condition={"field": "x", "op": "between", "value": 1})]
    response = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, steps)
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_condition"


def test_unknown_dependency_returns_422(client, factory, org_id, site_id):
    company = factory.company()
    steps = [_step(1, "A", depends_on=[9])]
    response = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, steps)
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_missing_business_object_returns_404(client, org_id, site_id):
    response = client.post(
        "/api/v1/sop/instances",
        json=_base_body(org_id, site_id, uuid.uuid4(), [_step(1, "A")]),
    )
    assert response.status_code == 404


def test_dispatch_unknown_instance_returns_404(client):
    response = client.post(f"/api/v1/sop/instances/{uuid.uuid4()}/dispatch")
    assert response.status_code == 404


def test_double_complete_returns_409(client, factory, org_id, site_id):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    created = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, [_step(1, "A")])
    )
    instance_id = created.json()["id"]
    todo = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch").json()["created"][0]

    assert client.post(f"/api/v1/sop/todos/{todo['id']}/complete").status_code == 200
    assert client.post(f"/api/v1/sop/todos/{todo['id']}/complete").status_code == 409


def test_skip_requires_reason(client, factory, org_id, site_id):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    created = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, [_step(1, "A")])
    )
    instance_id = created.json()["id"]
    todo = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch").json()["created"][0]

    response = client.post(f"/api/v1/sop/todos/{todo['id']}/skip", json={"reason": ""})
    assert response.status_code == 422


def test_completed_instance_dispatch_returns_409(client, factory, session, org_id, site_id):
    factory.employee("会员经理", "membership_manager")
    company = factory.company()
    created = client.post(
        "/api/v1/sop/instances", json=_base_body(org_id, site_id, company.id, [_step(1, "A")])
    )
    instance_id = created.json()["id"]
    instance = session.execute(
        select(SopInstance).where(SopInstance.id == uuid.UUID(instance_id))
    ).scalar_one()
    instance.status = "completed"
    session.commit()

    response = client.post(f"/api/v1/sop/instances/{instance_id}/dispatch")
    assert response.status_code == 409
