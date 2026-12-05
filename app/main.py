"""FastAPI 应用装配：异常映射 + 路由。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.config import get_settings
from app.errors import DomainError


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="SOP 待办派发与执行人解析", version="1.0.0")
    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": settings.service_name}

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(
            status_code=exc.http_status,
            content={"code": exc.code, "message": exc.message},
        )

    return app


app = create_app()
