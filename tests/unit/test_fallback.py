"""data.fallback wrapper 单元测试."""

from __future__ import annotations

import socket
from http.client import RemoteDisconnected

import pytest

from data import fallback


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# is_connection_error
# ---------------------------------------------------------------------- #
class TestIsConnectionError:
    @pytest.mark.parametrize("exc", [
        ConnectionError("reset"),
        ConnectionResetError("rst"),
        RemoteDisconnected("server closed"),
        TimeoutError("slow"),
        socket.timeout("timeout"),
        socket.gaierror("dns"),
        OSError("misc"),
    ])
    def test_stdlib_connection_errors_detected(self, exc: BaseException) -> None:
        assert fallback.is_connection_error(exc) is True

    def test_requests_proxy_error_detected(self) -> None:
        import requests

        assert fallback.is_connection_error(
            requests.exceptions.ProxyError("clash blocked")
        ) is True
        assert fallback.is_connection_error(
            requests.exceptions.ConnectionError("remote disconnected")
        ) is True
        assert fallback.is_connection_error(
            requests.exceptions.Timeout("slow")
        ) is True

    def test_value_error_not_connection(self) -> None:
        assert fallback.is_connection_error(ValueError("bad")) is False

    def test_key_error_not_connection(self) -> None:
        assert fallback.is_connection_error(KeyError("missing col")) is False


# ---------------------------------------------------------------------- #
# with_sina_fallback
# ---------------------------------------------------------------------- #
class TestWithSinaFallback:
    def test_primary_success_returns_primary(self) -> None:
        out = fallback.with_sina_fallback(
            primary=lambda: "east",
            fallback=lambda: "sina",
            label="indexes",
        )
        assert out == "east"

    def test_connection_error_triggers_fallback(
        self, caplog: pytest.LogCaptureFixture,
    ) -> None:
        def east() -> str:
            raise RemoteDisconnected("push2 closed")

        with caplog.at_level("INFO"):
            out = fallback.with_sina_fallback(
                primary=east,
                fallback=lambda: "sina",
                label="indices",
            )
        assert out == "sina"
        assert any(
            "indices" in r.message and "sina fallback" in r.message
            for r in caplog.records
        )

    def test_requests_connection_error_triggers_fallback(self) -> None:
        import requests

        def east() -> None:
            raise requests.exceptions.ConnectionError("proxy refused")

        out = fallback.with_sina_fallback(
            primary=east,
            fallback=lambda: "sina_result",
            label="board",
        )
        assert out == "sina_result"

    def test_non_network_exception_triggers_fallback_by_default(
        self, caplog: pytest.LogCaptureFixture,
    ) -> None:
        def east() -> None:
            raise KeyError("missing 板块名称")

        with caplog.at_level("WARNING"):
            out = fallback.with_sina_fallback(
                primary=east,
                fallback=lambda: "sina_result",
                label="industry_board",
            )
        assert out == "sina_result"
        # 非网络异常的 log 走 WARNING
        assert any(
            "non-network" in r.message and "industry_board" in r.message
            for r in caplog.records
        )

    def test_strict_mode_reraises_non_network(self) -> None:
        def east() -> None:
            raise KeyError("missing col")

        with pytest.raises(KeyError):
            fallback.with_sina_fallback(
                primary=east,
                fallback=lambda: "sina",
                label="strict",
                fallback_on_any_exception=False,
            )

    def test_strict_mode_still_falls_back_on_connection_error(self) -> None:
        def east() -> None:
            raise ConnectionError("reset")

        out = fallback.with_sina_fallback(
            primary=east,
            fallback=lambda: "sina",
            label="strict_net",
            fallback_on_any_exception=False,
        )
        assert out == "sina"

    def test_fallback_failure_raises(self) -> None:
        def east() -> None:
            raise ConnectionError("net down")

        def sina() -> None:
            raise ValueError("sina also dead")

        with pytest.raises(ValueError, match="sina also dead"):
            fallback.with_sina_fallback(
                primary=east, fallback=sina, label="both_dead",
            )


# ---------------------------------------------------------------------- #
# safe_call
# ---------------------------------------------------------------------- #
class TestSafeCall:
    def test_returns_value_on_success(self) -> None:
        out = fallback.safe_call(lambda: [1, 2, 3], default=[], label="t")
        assert out == [1, 2, 3]

    def test_returns_default_on_exception(
        self, caplog: pytest.LogCaptureFixture,
    ) -> None:
        def boom() -> list[int]:
            raise RuntimeError("kaboom")

        with caplog.at_level("WARNING"):
            out = fallback.safe_call(boom, default=[], label="ind_flow")
        assert out == []
        assert any("ind_flow" in r.message for r in caplog.records)
