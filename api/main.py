"""FastAPI 应用入口.

启动::

    .venv/bin/uvicorn api.main:app --reload --port 8000

健康检查::

    curl http://localhost:8000/api/health

OpenAPI 文档::

    open http://localhost:8000/docs
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from api.auth import get_or_create_token
from api.errors import (
    APIError,
    api_error_handler,
    broker_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from api.routers import (
    account,
    backtest,
    dashboard,
    health,
    market,
    risk,
    settings as settings_router,
    signals,
    strategies,
)
from broker.paper import (
    BrokerError,
    InsufficientCash,
    InsufficientPosition,
    InvalidOrder,
)


# ---------------------------------------------------------------------- #
# 日志
# ---------------------------------------------------------------------- #
def _setup_logging() -> None:
    level = os.environ.get("QT_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


# ---------------------------------------------------------------------- #
# App 工厂
# ---------------------------------------------------------------------- #
@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用启动 / 关闭钩子（替代 deprecated 的 on_event）."""
    cors_origins = app.state.cors_origins
    get_or_create_token()
    logging.getLogger(__name__).info(
        "Quant Trading API 启动 · CORS=%s · docs at /docs",
        cors_origins,
    )
    yield
    # 关闭时无需做特殊清理（依赖 lru_cache，进程结束即释放）


def create_app() -> FastAPI:
    _setup_logging()

    app = FastAPI(
        title="Quant Trading API",
        version=os.environ.get("QT_VERSION", "0.1.0"),
        description=(
            "本地单用户量化交易控制台后端。Bearer Token 鉴权，"
            "前端 Next.js 通过同一 token 访问。"
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=_lifespan,
    )

    # ---- CORS（开发期允许 localhost:3000，生产同源） -------------------- #
    cors_origins = [
        o.strip()
        for o in os.environ.get(
            "QT_CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        ).split(",")
        if o.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.cors_origins = cors_origins

    # ---- 异常处理器 ---------------------------------------------------- #
    app.add_exception_handler(APIError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    # broker 业务异常 → 422 + 具体错误码
    app.add_exception_handler(BrokerError, broker_error_handler)
    app.add_exception_handler(InsufficientCash, broker_error_handler)
    app.add_exception_handler(InsufficientPosition, broker_error_handler)
    app.add_exception_handler(InvalidOrder, broker_error_handler)
    app.add_exception_handler(ValueError, broker_error_handler)
    # 兜底（生产环境捕获所有未处理异常）
    app.add_exception_handler(Exception, unhandled_error_handler)

    # ---- 路由 --------------------------------------------------------- #
    app.include_router(health.router)
    app.include_router(account.router)
    app.include_router(dashboard.router)
    app.include_router(settings_router.router)
    app.include_router(risk.router)
    app.include_router(market.router)
    app.include_router(strategies.router)
    app.include_router(signals.router)
    app.include_router(backtest.router)

    return app


app = create_app()
