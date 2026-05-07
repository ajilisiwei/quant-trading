"""FastAPI 后端入口.

直接 import 项目内的现有 Python 模块（broker / risk / signals / ...），
不重复实现业务逻辑，只在路由层做参数校验与响应序列化。

启动::

    uvicorn api.main:app --host 0.0.0.0 --port 3040 --reload

或开发期::

    .venv/bin/python -m uvicorn api.main:app --reload --port 3040
"""

from api.main import app

__all__ = ["app"]
