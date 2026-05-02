"""Replay runner 单元测试.

策略：把 ``scripts.eod_pipeline.main`` / ``scripts.eod_match.main`` 用 monkeypatch 替换，
不真的跑 EOD pipeline，只验证 ReplaySession 的编排 / 时钟管理 / 临时目录清理逻辑。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from broker import accounts as accounts_mod
from replay.runner import (
    AccountConfig,
    PerformanceMetrics,
    ReplayConfig,
    ReplayDayResult,
    ReplayProgress,
    ReplaySession,
    compute_performance_metrics,
    generate_trading_days,
    next_trading_day,
    run_replay,
)
from utils.clock import VirtualClock, WallClock, get_clock, set_clock


# ---------------------------------------------------------------------- #
# fake pipeline / match
# ---------------------------------------------------------------------- #
def _make_eod_result(target_date: date) -> SimpleNamespace:
    return SimpleNamespace(
        target_date=target_date,
        signals_total=3,
        signals_passed=2,
        signals_blocked=1,
        signals_halted=0,
        pending_enqueued=2,
        push_success=True,
        elapsed_seconds=0.01,
        accounts_breakdown={},
        accounts_processed=[],
        log_path=Path("/tmp/fake.json"),
    )


def _make_match_result(target_date: date) -> SimpleNamespace:
    return SimpleNamespace(
        target_date=target_date,
        filled=1,
        partial=0,
        cancelled_breakdown={"cancelled_limit_up": 1},
        push_success=True,
        elapsed_seconds=0.005,
    )


@pytest.fixture
def patched_pipeline(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """Patch eod_pipeline.main 与 eod_match.main 使其返回预制结果."""
    from scripts import eod_match, eod_pipeline

    calls: dict[str, list] = {"pipeline": [], "match": []}

    def fake_pipeline(
        target_date=None, account_ids=None, push=True, **kwargs
    ):
        calls["pipeline"].append(
            {
                "target_date": target_date,
                "account_ids": list(account_ids or []),
                "push": push,
            }
        )
        return _make_eod_result(target_date)

    def fake_match(target_date=None, push=True, **kwargs):
        calls["match"].append(
            {"target_date": target_date, "push": push, **kwargs}
        )
        return _make_match_result(target_date)

    monkeypatch.setattr(eod_pipeline, "main", fake_pipeline)
    monkeypatch.setattr(eod_match, "main", fake_match)
    return calls


@pytest.fixture(autouse=True)
def _reset_default_manager(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """避免任何 replay 误用 default manager 时污染 ``data/accounts.db``."""
    isolated = accounts_mod.AccountManager(
        registry_path=tmp_path / "default_accounts.db",
        accounts_dir=tmp_path / "default_accounts",
    )
    monkeypatch.setattr(accounts_mod, "_DEFAULT", isolated)
    yield
    accounts_mod._DEFAULT = None


# ---------------------------------------------------------------------- #
# generate_trading_days / next_trading_day
# ---------------------------------------------------------------------- #
def test_generate_trading_days_skips_weekends() -> None:
    # 2024-01-05 (Fri) → 2024-01-09 (Tue)
    days = generate_trading_days(date(2024, 1, 5), date(2024, 1, 9))
    assert days == [
        date(2024, 1, 5),
        date(2024, 1, 8),
        date(2024, 1, 9),
    ]


def test_generate_trading_days_no_skip() -> None:
    days = generate_trading_days(
        date(2024, 1, 6), date(2024, 1, 8), skip_weekends=False
    )
    assert len(days) == 3


def test_generate_trading_days_empty_when_end_before_start() -> None:
    assert generate_trading_days(date(2024, 1, 10), date(2024, 1, 5)) == []


def test_next_trading_day_skips_weekend() -> None:
    # Friday → Monday
    assert next_trading_day(date(2024, 1, 5)) == date(2024, 1, 8)
    # Saturday's next trading day should also be Monday
    assert next_trading_day(date(2024, 1, 6)) == date(2024, 1, 8)


# ---------------------------------------------------------------------- #
# compute_performance_metrics
# ---------------------------------------------------------------------- #
def _mk_day(d: date, value: float, account_id: int = 1) -> ReplayDayResult:
    from replay.runner import AccountSnapshot

    return ReplayDayResult(
        date=d,
        pipeline_signals=0,
        matched=0,
        cancelled=0,
        partial=0,
        account_snapshots={
            account_id: AccountSnapshot(
                account_id=account_id,
                name="t",
                portfolio_value=value,
                cash=value,
                positions_value=0.0,
            )
        },
    )


def test_compute_metrics_total_return() -> None:
    days = [
        _mk_day(date(2024, 1, 2), 1_000_000.0),
        _mk_day(date(2024, 1, 3), 1_010_000.0),
        _mk_day(date(2024, 1, 4), 1_050_000.0),
    ]
    m = compute_performance_metrics(days, account_id=1)
    assert m.total_return_pct == pytest.approx(5.0, abs=1e-6)
    # max drawdown should be 0 (monotonically increasing)
    assert m.max_drawdown_pct == pytest.approx(0.0, abs=1e-6)


def test_compute_metrics_with_drawdown() -> None:
    # peak 1.10, trough 1.00 → dd = (1.0 - 1.1)/1.1 = -9.09%
    days = [
        _mk_day(date(2024, 1, 2), 1.0),
        _mk_day(date(2024, 1, 3), 1.1),
        _mk_day(date(2024, 1, 4), 1.0),
    ]
    m = compute_performance_metrics(days, account_id=1)
    assert m.max_drawdown_pct == pytest.approx(9.0909, abs=1e-2)


def test_compute_metrics_insufficient_data() -> None:
    days = [_mk_day(date(2024, 1, 2), 1.0)]
    m = compute_performance_metrics(days, account_id=1)
    assert m == PerformanceMetrics(0.0, 0.0, 0.0, 0.0)


# ---------------------------------------------------------------------- #
# ReplaySession.run
# ---------------------------------------------------------------------- #
def _basic_config(use_temp: bool = True) -> ReplayConfig:
    return ReplayConfig(
        start_date=date(2024, 1, 8),  # Mon
        end_date=date(2024, 1, 8),  # 单日
        accounts=(
            AccountConfig(
                name="SMA test",
                initial_cash=1_000_000.0,
                strategy_id="sma_cross",
            ),
        ),
        push_to_feishu=False,
        use_temporary_dir=use_temp,
    )


def test_single_day_replay_success(patched_pipeline: dict[str, list]) -> None:
    cfg = _basic_config()
    report = run_replay(cfg)

    assert len(report.days) == 1
    assert report.days[0].pipeline_signals == 3
    assert report.days[0].matched == 1
    assert report.days[0].cancelled == 1
    assert report.days[0].error is None
    # 1 个账户，metrics 计算（单日数据不足，应返回 0）
    assert len(report.metrics) == 1
    assert len(patched_pipeline["pipeline"]) == 1
    assert len(patched_pipeline["match"]) == 1
    # 撮合 target 应为 T+1（Tue）
    assert patched_pipeline["match"][0]["target_date"] == date(2024, 1, 9)


def test_multi_day_progress_callback(patched_pipeline: dict[str, list]) -> None:
    cfg = ReplayConfig(
        start_date=date(2024, 1, 8),
        end_date=date(2024, 1, 10),
        accounts=(
            AccountConfig(
                name="SMA test",
                initial_cash=1_000_000.0,
                strategy_id="sma_cross",
            ),
        ),
        push_to_feishu=False,
    )
    progress: list[ReplayProgress] = []
    report = run_replay(cfg, progress_callback=lambda p: progress.append(p))

    assert len(report.days) == 3
    # 每天发 2 个 progress 事件: "day started" + "day completed"
    assert len(progress) == 6
    started = [p for p in progress if p.last_event == "day started"]
    completed = [p for p in progress if p.last_event == "day completed"]
    assert len(started) == 3
    assert len(completed) == 3
    # day started 在 day_index, day completed 在 day_index+1
    assert started[0].days_processed == 0
    assert completed[0].days_processed == 1
    assert completed[-1].days_processed == 3
    assert completed[-1].total_days == 3
    assert started[0].current_date == date(2024, 1, 8)


def test_temporary_dir_cleanup(patched_pipeline: dict[str, list]) -> None:
    """use_temporary_dir=True 跑完后 artifacts_path 应为 None 且目录被清."""
    cfg = _basic_config(use_temp=True)
    captured_paths: list[Path] = []

    # 通过包裹 ReplaySession 拿到 session._cleanup_dir
    session = ReplaySession(cfg)
    try:
        report = session.run()
        assert session._cleanup_dir is not None
        captured_paths.append(session._cleanup_dir)
        assert session._cleanup_dir.exists()
    finally:
        session.close()

    assert report.artifacts_path is None
    # close 之后目录被删
    assert not captured_paths[0].exists()


def test_persistent_dir_does_not_get_cleaned(
    patched_pipeline: dict[str, list],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """use_temporary_dir=False 时使用 default manager，跑完仍保留账户."""
    # default manager 已被 fixture 重定向到 tmp_path 隔离区
    cfg = _basic_config(use_temp=False)
    report = run_replay(cfg)
    assert report.artifacts_path is None  # 持久化模式不返回 artifacts
    # default manager 里应有账户存在
    mgr = accounts_mod.get_default_manager()
    specs = mgr.list()
    assert len(specs) >= 1
    assert any(s.name == "SMA test" for s in specs)
    # report.accounts_final 也应包含
    assert len(report.accounts_final) == 1


def test_clock_restored_on_pipeline_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pipeline 抛错应不中断回放，且时钟在 finally 必须恢复."""
    from scripts import eod_match, eod_pipeline

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic pipeline boom")

    def ok_match(target_date=None, **kwargs):
        return _make_match_result(target_date)

    monkeypatch.setattr(eod_pipeline, "main", boom)
    monkeypatch.setattr(eod_match, "main", ok_match)

    original = get_clock()
    cfg = _basic_config()
    report = run_replay(cfg)
    # 时钟应恢复
    assert get_clock() is original
    # 当日 result 应记录 error
    assert len(report.days) == 1
    assert report.days[0].error is not None
    assert "synthetic pipeline boom" in report.days[0].error
    assert report.days[0].pipeline_signals == 0  # pipeline 未成功


def test_clock_restored_when_unexpected_exception() -> None:
    """即使 ReplaySession 内部抛非 pipeline 异常，set_clock 仍要恢复."""
    original = WallClock()
    set_clock(original)
    try:
        captured = get_clock()

        # 非法 config 触发 dataclass 校验；
        # 但 ReplayConfig 是 frozen dataclass，会立即抛错；
        # 用一个更可控的方式：MAGIC patch _setup_manager 抛错
        cfg = ReplayConfig(
            start_date=date(2024, 1, 8),
            end_date=date(2024, 1, 8),
            accounts=(
                AccountConfig(
                    name="x", initial_cash=1.0, strategy_id="sma_cross"
                ),
            ),
        )

        class BoomSession(ReplaySession):
            def _setup_manager(self):  # type: ignore[override]
                raise RuntimeError("synthetic setup boom")

        with pytest.raises(RuntimeError, match="synthetic setup boom"):
            with BoomSession(cfg) as s:
                s.run()
        # 关键不变量
        assert get_clock() is captured
    finally:
        set_clock(WallClock())


# ---------------------------------------------------------------------- #
# 时钟在 EOD pipeline 内部确实是 VirtualClock
# ---------------------------------------------------------------------- #
def test_pipeline_sees_virtual_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_dates: list[date] = []
    seen_virtual: list[bool] = []

    def fake_pipeline(target_date=None, account_ids=None, push=True, **kw):
        clk = get_clock()
        seen_virtual.append(clk.is_virtual())
        if clk.is_virtual():
            seen_dates.append(clk.today())
        return _make_eod_result(target_date)

    def fake_match(target_date=None, **kw):
        return _make_match_result(target_date)

    from scripts import eod_match, eod_pipeline

    monkeypatch.setattr(eod_pipeline, "main", fake_pipeline)
    monkeypatch.setattr(eod_match, "main", fake_match)

    cfg = _basic_config()
    run_replay(cfg)
    assert seen_virtual == [True]
    assert seen_dates == [date(2024, 1, 8)]
