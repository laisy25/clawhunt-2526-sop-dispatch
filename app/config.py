"""运行配置：只从环境变量读取，不接受代码内写死的连接串或密钥。

本单范围只用到两类配置：
  * SOP_DATABASE_URL        —— 业务库（PostgreSQL 16）连接串
  * SOP_NOTIFY_WEBHOOK_URL  —— 通知接口桩地址；为空时写本地通知日志，不外发
其余是超时/批量上限，全部有默认值，便于本机与 CI 复用同一份代码。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


class ConfigError(RuntimeError):
    """缺少必需环境变量时抛出，启动即失败而不是运行到一半才炸。"""


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


@dataclass(frozen=True)
class Settings:
    database_url: str
    notify_webhook_url: str | None
    notify_timeout_seconds: float
    dispatch_lock_timeout_ms: int
    timezone_name: str
    service_name: str = "sop-dispatch"

    @classmethod
    def from_env(cls) -> "Settings":
        database_url = _env("SOP_DATABASE_URL") or _env("DATABASE_URL")
        if not database_url:
            raise ConfigError(
                "缺少 SOP_DATABASE_URL（或 DATABASE_URL）："
                "示例 postgresql+psycopg://postgres@127.0.0.1:5437/sop_dispatch"
            )
        timeout_raw = _env("SOP_NOTIFY_TIMEOUT_SECONDS", "3.0")
        try:
            timeout = float(timeout_raw)
        except ValueError as exc:  # pragma: no cover - 只在配置写错时触发
            raise ConfigError("SOP_NOTIFY_TIMEOUT_SECONDS 必须是数字") from exc
        if timeout <= 0:
            raise ConfigError("SOP_NOTIFY_TIMEOUT_SECONDS 必须大于 0")
        lock_raw = _env("SOP_DISPATCH_LOCK_TIMEOUT_MS", "3000")
        try:
            lock_timeout = int(lock_raw)
        except ValueError as exc:  # pragma: no cover
            raise ConfigError("SOP_DISPATCH_LOCK_TIMEOUT_MS 必须是整数") from exc
        return cls(
            database_url=database_url,
            notify_webhook_url=_env("SOP_NOTIFY_WEBHOOK_URL"),
            notify_timeout_seconds=timeout,
            dispatch_lock_timeout_ms=lock_timeout,
            timezone_name=_env("SOP_TIMEZONE", "Asia/Shanghai") or "Asia/Shanghai",
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()


def reset_settings_cache() -> None:
    """测试里改完环境变量后调用，避免缓存串场。"""
    get_settings.cache_clear()
