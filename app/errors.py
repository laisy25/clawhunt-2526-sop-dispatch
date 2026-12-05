"""领域错误：HTTP 层只做映射，业务规则不写在路由里。"""

from __future__ import annotations


class DomainError(RuntimeError):
    code = "domain_error"
    http_status = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    code = "not_found"
    http_status = 404


class ValidationError(DomainError):
    code = "validation_error"
    http_status = 422


class ConflictError(DomainError):
    code = "conflict"
    http_status = 409


class ConditionError(ValidationError):
    """condition 表达式写错属于配置错误，必须显式报错，不能静默当成不满足。"""

    code = "invalid_condition"
