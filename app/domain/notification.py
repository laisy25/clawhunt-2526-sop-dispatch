"""通知接口桩。

派发成功后调用通知接口提醒执行人：本单只负责「调用 + 落日志」，
真正的微信/短信通道属于后续工单。SOP_NOTIFY_WEBHOOK_URL 为空时写本地日志，
不向任何外部地址发数据（客户要求数据不出境、不引第三方 SDK）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings


@dataclass
class NotificationResult:
    status: str  # sent | failed
    error: str | None = None


class NotificationSink(Protocol):
    name: str

    def send(self, payload: dict[str, Any]) -> NotificationResult: ...


@dataclass
class InMemoryNotificationSink:
    """测试与本地演示用：只记录，不联网。"""

    name: str = "stub"
    sent: list[dict[str, Any]] = field(default_factory=list)
    fail_on_titles: set[str] = field(default_factory=set)

    def send(self, payload: dict[str, Any]) -> NotificationResult:
        if payload.get("title") in self.fail_on_titles:
            return NotificationResult(status="failed", error="synthetic_channel_error")
        self.sent.append(payload)
        return NotificationResult(status="sent")


@dataclass
class HttpNotificationSink:
    """把通知 POST 到 SOP_NOTIFY_WEBHOOK_URL；超时/非 2xx 记为 failed，不阻塞派发。"""

    url: str
    timeout_seconds: float = 3.0
    name: str = "http_stub"

    def send(self, payload: dict[str, Any]) -> NotificationResult:
        try:
            response = httpx.post(self.url, json=payload, timeout=self.timeout_seconds)
        except httpx.HTTPError as exc:
            return NotificationResult(status="failed", error=f"{type(exc).__name__}: {exc}")
        if 200 <= response.status_code < 300:
            return NotificationResult(status="sent")
        return NotificationResult(status="failed", error=f"http_status={response.status_code}")


class LocalLogSink:
    """未配置通知地址时使用：只写 notification_log，明确不外发。"""

    name = "local_log"

    def send(self, payload: dict[str, Any]) -> NotificationResult:  # noqa: ARG002
        return NotificationResult(status="sent")


def build_sink(settings: Settings) -> NotificationSink:
    if settings.notify_webhook_url:
        return HttpNotificationSink(
            url=settings.notify_webhook_url, timeout_seconds=settings.notify_timeout_seconds
        )
    return LocalLogSink()
