"""condition 求值器单元测试：组合、比较、缺失字段与配置错误。"""

from __future__ import annotations

import pytest

from app.domain.condition import evaluate, validate_condition
from app.errors import ConditionError

CONTEXT = {
    "object": {
        "facts": {"member_level": "gold", "employees": 120, "tags": ["key", "new"]},
        "owner_role_code": "membership_manager",
    }
}


def test_none_condition_is_always_true():
    assert evaluate(None, CONTEXT) is True


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ({"field": "object.facts.member_level", "op": "eq", "value": "gold"}, True),
        ({"field": "object.facts.member_level", "op": "ne", "value": "silver"}, True),
        ({"field": "object.facts.member_level", "op": "in", "value": ["gold", "platinum"]}, True),
        ({"field": "object.facts.member_level", "op": "not_in", "value": ["silver"]}, True),
        ({"field": "object.facts.employees", "op": "gt", "value": 100}, True),
        ({"field": "object.facts.employees", "op": "gte", "value": 120}, True),
        ({"field": "object.facts.employees", "op": "lt", "value": 200}, True),
        ({"field": "object.facts.employees", "op": "lte", "value": 120}, True),
        ({"field": "object.facts.tags", "op": "contains", "value": "key"}, True),
        ({"field": "object.owner_role_code", "op": "exists"}, True),
        ({"field": "object.facts.missing", "op": "not_exists"}, True),
        ({"field": "object.facts.missing", "op": "eq", "value": 1}, False),
        ({"field": "object.facts.employees", "op": "gt", "value": "100"}, False),
    ],
)
def test_leaf_operators(condition, expected):
    assert evaluate(condition, CONTEXT) is expected


def test_all_and_any_and_not():
    assert evaluate(
        {"all": [{"field": "object.facts.member_level", "op": "eq", "value": "gold"},
                 {"field": "object.facts.employees", "op": "gte", "value": 100}]},
        CONTEXT,
    )
    assert not evaluate(
        {"all": [{"field": "object.facts.member_level", "op": "eq", "value": "gold"},
                 {"field": "object.facts.employees", "op": "gte", "value": 500}]},
        CONTEXT,
    )
    assert evaluate(
        {"any": [{"field": "object.facts.member_level", "op": "eq", "value": "silver"},
                 {"field": "object.facts.employees", "op": "gte", "value": 100}]},
        CONTEXT,
    )
    assert evaluate({"not": {"field": "object.facts.member_level", "op": "eq", "value": "silver"}}, CONTEXT)


@pytest.mark.parametrize(
    "condition",
    [
        "not-an-object",
        {"field": "object.facts.member_level", "op": "between", "value": 1},
        {"field": "object.facts.member_level"},
        {"field": "", "op": "eq", "value": 1},
        {"field": "x", "op": "in", "value": "gold"},
        {"all": []},
        {"all": [{"field": "x", "op": "eq", "value": 1}], "any": []},
        {"field": "x", "op": "eq", "value": 1, "unexpected": True},
    ],
)
def test_malformed_conditions_raise(condition):
    with pytest.raises(ConditionError):
        validate_condition(condition)


def test_list_index_field_lookup():
    context = {"object": {"facts": {"levels": ["silver", "gold"]}}}
    assert evaluate({"field": "object.facts.levels.1", "op": "eq", "value": "gold"}, context)
