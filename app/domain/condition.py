"""condition 求值：只支持派发所需的轻量表达式，复杂 DSL 不在本单范围。

结构（JSONB，随步骤一起下发）：
  组合：{"all": [...]} | {"any": [...]} | {"not": {...}}
  叶子：{"field": "object.facts.member_level", "op": "eq", "value": "gold"}

field 用点号在上下文里逐层取；取不到时叶子视为「不满足」，但表达式本身写错
（未知 op / 缺字段 / 类型不是对象）一律抛 ConditionError —— 配置错误静默当跳过，
会让待办悄悄消失，这是线上最难查的一类事故。
"""

from __future__ import annotations

from typing import Any

from app.errors import ConditionError

_MISSING = object()

_COMPARE_OPS = {"gt", "gte", "lt", "lte"}
_LEAF_OPS = {
    "eq",
    "ne",
    "in",
    "not_in",
    "gt",
    "gte",
    "lt",
    "lte",
    "exists",
    "not_exists",
    "contains",
}
_GROUP_KEYS = {"all", "any", "not"}


def _lookup(context: Any, field: str) -> Any:
    node = context
    for part in field.split("."):
        if isinstance(node, dict):
            if part not in node:
                return _MISSING
            node = node[part]
        elif isinstance(node, list) and part.isdigit():
            index = int(part)
            if index >= len(node):
                return _MISSING
            node = node[index]
        else:
            return _MISSING
    return node


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_condition(condition: Any, *, path: str = "condition") -> None:
    if condition is None:
        return
    if not isinstance(condition, dict):
        raise ConditionError(f"{path} 必须是对象")
    keys = set(condition)
    if keys & _GROUP_KEYS:
        unknown = keys - _GROUP_KEYS
        if unknown:
            raise ConditionError(f"{path} 含未知键: {', '.join(sorted(unknown))}")
        if len(keys & _GROUP_KEYS) != 1:
            raise ConditionError(f"{path} 只能使用 all / any / not 之一")
        if "not" in condition:
            validate_condition(condition["not"], path=f"{path}.not")
            return
        group = "all" if "all" in condition else "any"
        children = condition[group]
        if not isinstance(children, list) or not children:
            raise ConditionError(f"{path}.{group} 必须是非空数组")
        for index, child in enumerate(children):
            validate_condition(child, path=f"{path}.{group}[{index}]")
        return

    if "field" not in condition or "op" not in condition:
        raise ConditionError(f"{path} 缺少 field 或 op")
    if not isinstance(condition["field"], str) or not condition["field"].strip():
        raise ConditionError(f"{path}.field 必须是非空字符串")
    op = condition["op"]
    if op not in _LEAF_OPS:
        raise ConditionError(f"{path}.op 不支持: {op}")
    if op in {"in", "not_in"}:
        operand = condition.get("value")
        if not isinstance(operand, list):
            raise ConditionError(f"{path}.value 在 {op} 下必须是数组")
    if op in _COMPARE_OPS and "value" not in condition:
        raise ConditionError(f"{path} 缺少 value")
    extra = keys - {"field", "op", "value"}
    if extra:
        raise ConditionError(f"{path} 含未知键: {', '.join(sorted(extra))}")


def evaluate(condition: Any, context: dict[str, Any]) -> bool:
    """返回 condition 是否满足；condition 为 None 视为满足。"""
    validate_condition(condition)
    if condition is None:
        return True
    return _eval(condition, context)


def _eval(node: dict[str, Any], context: dict[str, Any]) -> bool:
    if "not" in node:
        return not _eval(node["not"], context)
    if "all" in node:
        return all(_eval(child, context) for child in node["all"])
    if "any" in node:
        return any(_eval(child, context) for child in node["any"])

    actual = _lookup(context, node["field"])
    op = node["op"]

    if op == "exists":
        return actual is not _MISSING and actual is not None
    if op == "not_exists":
        return actual is _MISSING or actual is None
    if actual is _MISSING:
        return False

    expected = node.get("value")
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return actual in expected
    if op == "not_in":
        return actual not in expected
    if op == "contains":
        if isinstance(actual, (list, tuple, set)):
            return expected in actual
        if isinstance(actual, str):
            return str(expected) in actual
        return False
    if op in _COMPARE_OPS:
        if not (_is_number(actual) and _is_number(expected)):
            return False
        if op == "gt":
            return actual > expected
        if op == "gte":
            return actual >= expected
        if op == "lt":
            return actual < expected
        return actual <= expected
    raise ConditionError(f"不支持的 op: {op}")  # pragma: no cover - validate 已拦截
