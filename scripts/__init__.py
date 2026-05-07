"""定时任务子包.

CLI 入口（``python -m scripts.xxx``）默认不会经过 uvicorn 加载 .env，
导致 ``QT_FEISHU_WEBHOOK`` / ``QT_API_TOKEN`` 等业务变量缺失。
此处统一在 import 时加载一次 .env，保证脚本本地直跑与 Docker（env_file
注入）行为一致。已存在的环境变量不会被覆盖（``override=False``）。
"""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    _ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
    if _ENV_PATH.exists() and not os.environ.get("QT_DISABLE_DOTENV"):
        load_dotenv(_ENV_PATH, override=False)
except ImportError:  # python-dotenv 未安装时静默 fallback
    pass
