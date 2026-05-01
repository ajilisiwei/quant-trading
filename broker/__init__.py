"""Broker 接口与实现.

目前提供本地模拟账户 :class:`PaperBroker`（SQLite 持久化）。
未来对接真实券商 API 时只需实现同一组 :class:`BrokerProtocol` 接口即可。

典型用法::

    from broker import open_paper_broker

    broker = open_paper_broker()
    ctx = broker.get_risk_context(prices={"600506": 22.64})
    broker.submit_order(code="600506", name="统一股份", side="BUY", price=22.64, qty=100)
    broker.take_snapshot(prices={"600506": 22.64})
"""

from broker.config_loader import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    PaperBrokerConfig,
    load_paper_broker_config,
    open_paper_broker,
)
from broker.paper import (
    DEFAULT_COMMISSION,
    DEFAULT_INITIAL_CASH,
    BrokerError,
    InsufficientCash,
    InsufficientPosition,
    InvalidOrder,
    PaperBroker,
)
from broker.protocol import (
    AccountSnapshot,
    BrokerProtocol,
    Trade,
)

__all__ = [
    # protocol
    "BrokerProtocol",
    "Trade",
    "AccountSnapshot",
    # paper broker
    "PaperBroker",
    "BrokerError",
    "InsufficientCash",
    "InsufficientPosition",
    "InvalidOrder",
    "DEFAULT_INITIAL_CASH",
    "DEFAULT_COMMISSION",
    # config
    "PaperBrokerConfig",
    "load_paper_broker_config",
    "open_paper_broker",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_DB_PATH",
]
