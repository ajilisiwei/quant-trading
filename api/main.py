"""FastAPI 应用入口.

启动::

    .venv/bin/uvicorn api.main:app --reload --port 3040

健康检查::

    curl http://localhost:3040/api/health

OpenAPI 文档::

    open http://localhost:3040/docs
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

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
    accounts,
    auth as auth_router,
    backtest,
    dashboard,
    data as data_router,
    eod,
    health,
    llm_chat,
    llm_strategy,
    market,
    market_brief,
    replay,
    reports,
    research,
    risk,
    sectors,
    settings as settings_router,
    signals,
    strategies,
    system as system_router,
)
from broker.paper import (
    BrokerError,
    InsufficientCash,
    InsufficientPosition,
    InvalidOrder,
)


# ---------------------------------------------------------------------- #
# .env 加载（uvicorn 不会自动读，必须显式加载一次）
# ---------------------------------------------------------------------- #
def _load_dotenv() -> None:
    """从项目根 ``.env`` 加载 ``QT_*`` 等环境变量到 ``os.environ``.

    优先级：**真实 shell env > .env**（``override=False``）—— 这样
    ``QT_FEISHU_WEBHOOK="..." uvicorn ...`` 形式仍能覆盖文件值。

    ``python-dotenv`` 是 akshare 的间接依赖，必然在 venv 里；为防止极端
    场景下缺失，import 失败时静默降级。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        logging.getLogger(__name__).warning(
            "python-dotenv 未安装；跳过 .env 加载。"
            "在 .env 中配置 QT_* 变量将不会生效。"
        )
        return

    project_root = Path(__file__).resolve().parent.parent
    env_file = project_root / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
        logging.getLogger(__name__).info("已加载 %s", env_file)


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
    # 首次启动：若 accounts 表为空，种入 4 个默认账户
    try:
        from api.routers.accounts import seed_default_accounts

        seed_default_accounts()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "seed_default_accounts 失败（不影响 API 启动）: %s", exc
        )

    # 重新注册已 promote 的 AI 策略（_STRATEGY_REGISTRY 是进程级 dict，
    # 重启后丢失；从数据库重建）
    try:
        from llm.strategy.store import get_strategy_store
        from strategies.dsl.compiler import compile_dsl
        from strategies.dsl.registry import promote_dsl
        from strategies.dsl.spec import validate_dsl_payload

        restored = 0
        for s in get_strategy_store().list(latest_per_name=True):
            if not s.promoted:
                continue
            try:
                dsl = validate_dsl_payload(s.dsl)
                klass = compile_dsl(dsl)
                promote_dsl(s.runtime_id(), klass)
                restored += 1
            except Exception as inner:  # noqa: BLE001
                logging.getLogger(__name__).warning(
                    "重新注册 AI 策略 %s 失败: %s", s.runtime_id(), inner
                )
        if restored:
            logging.getLogger(__name__).info("已重建 %d 个 AI 策略到 registry", restored)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "AI 策略重建跳过（不影响 API 启动）: %s", exc
        )

    logging.getLogger(__name__).info(
        "Quant Trading API 启动 · CORS=%s · docs at /docs",
        cors_origins,
    )
    yield
    # 关闭时无需做特殊清理（依赖 lru_cache，进程结束即释放）


def create_app() -> FastAPI:
    _setup_logging()
    _load_dotenv()
    # 绕开 Clash TUN fake-ip：对 *.eastmoney.com 用公共 DNS 解析真实 IP，
    # 避免 push2 系列接口（板块资金流 / 行业概念 / 指数）拿到 198.18.x
    # 后被路由到不可达节点 → RemoteDisconnected。
    try:
        from utils.dns_bypass import install_bypass
        install_bypass()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("DNS bypass 安装失败: %s", exc)
    # 东财反爬 patch（QT_EASTMONEY_PATCH=1 时生效）：注入 NID cookie +
    # 随机 UA + 短延迟，绕过 push2.eastmoney.com 服务器对默认 requests
    # UA 的 RemoteDisconnected 拒绝。移植自 ZhuLinsen/daily_stock_analysis#453
    try:
        from utils.eastmoney_patch import install_patch as _install_em
        _install_em()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("eastmoney_patch 安装失败: %s", exc)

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

    # ---- CORS（开发期允许 localhost:3050，生产同源） -------------------- #
    cors_origins = [
        o.strip()
        for o in os.environ.get(
            "QT_CORS_ORIGINS",
            "http://localhost:3050,http://127.0.0.1:3050",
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
    app.include_router(auth_router.router)
    app.include_router(account.router)
    app.include_router(accounts.router)
    app.include_router(dashboard.router)
    app.include_router(settings_router.router)
    app.include_router(system_router.router)
    app.include_router(risk.router)
    app.include_router(market.router)
    app.include_router(sectors.router)
    app.include_router(strategies.router)
    app.include_router(signals.router)
    app.include_router(backtest.router)
    app.include_router(data_router.router)
    app.include_router(research.router)
    app.include_router(eod.router)
    app.include_router(replay.router)
    app.include_router(reports.router)
    app.include_router(llm_chat.router)
    app.include_router(llm_strategy.router)
    app.include_router(market_brief.router)

    return app


app = create_app()
