"""``research.ic_monitor`` 单元测试 — Sprint 11 §4.8.

构造 in-memory 的 :class:`FactorHistoryStore` + synthetic 日线，断言：

1. 因子值完美预测 forward_return → IC ≈ 1；
2. 随机因子 → |IC| 接近 0；
3. 连续 3 个月 |IC|<0.02 → ``detect_failing_factors`` 标记失效；
4. ``auto_adjust_weights`` 强 IC 因子获更高权重，弱因子降到 floor。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from data.factor_history import FactorHistoryStore
from research.ic_monitor import (
    DEFAULT_WEIGHT_FLOOR_PCT,
    FAILING_THRESHOLD,
    auto_adjust_weights,
    compute_factor_ic,
    detect_failing_factors,
    main as ic_main,
    spearman_ic,
)


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# fixtures
# ---------------------------------------------------------------------- #
class _FakeScore:
    def __init__(
        self, score: float, sub_scores: dict[str, float], signal: str = "BUY"
    ) -> None:
        self.score = score
        self.sub_scores = sub_scores
        self.signal = signal


@pytest.fixture
def store(tmp_path: Path) -> FactorHistoryStore:
    return FactorHistoryStore(db_path=tmp_path / "fh.db")


def _make_daily_loader(
    closes_by_code: dict[str, list[tuple[str, float]]],
) -> Any:
    """把 ``{code: [(date, close), ...]}`` 包成 loader 回调。"""

    def _load(code: str) -> pd.DataFrame | None:
        rows = closes_by_code.get(code)
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=["date", "close"])
        return df

    return _load


# ---------------------------------------------------------------------- #
# spearman_ic
# ---------------------------------------------------------------------- #
def test_spearman_ic_perfect_correlation() -> None:
    fv = [1.0, 2.0, 3.0, 4.0, 5.0]
    fr = [0.01, 0.02, 0.03, 0.04, 0.05]
    assert spearman_ic(fv, fr) == pytest.approx(1.0, abs=1e-9)


def test_spearman_ic_perfect_negative_correlation() -> None:
    fv = [1.0, 2.0, 3.0, 4.0, 5.0]
    fr = [0.05, 0.04, 0.03, 0.02, 0.01]
    assert spearman_ic(fv, fr) == pytest.approx(-1.0, abs=1e-9)


def test_spearman_ic_handles_short_input() -> None:
    assert spearman_ic([], []) == 0.0
    assert spearman_ic([1.0], [0.5]) == 0.0


# ---------------------------------------------------------------------- #
# compute_factor_ic
# ---------------------------------------------------------------------- #
def test_compute_factor_ic_perfect_predictor(
    store: FactorHistoryStore,
) -> None:
    """每只 code 一条记录，因子值越大 → 5 日后涨幅越大 → IC ≈ 1。"""
    end_date = date(2026, 4, 30)
    base_date = end_date - timedelta(days=30)

    closes_by_code: dict[str, list[tuple[str, float]]] = {}
    n = 40  # ≥ MIN_SAMPLE_SIZE
    for i in range(n):
        code = f"{600000 + i:06d}"
        # 因子值 = i；未来涨幅 = i * 0.001（严格单增）
        sub = {"trend": float(i)}
        store.record_score(
            base_date.strftime("%Y-%m-%d"), code, _FakeScore(50.0, sub)
        )
        # 构造 close 序列：第 0 日 100，第 5 日 100 * (1 + i*0.001)
        rows: list[tuple[str, float]] = []
        for k in range(10):
            d = (base_date + timedelta(days=k)).strftime("%Y-%m-%d")
            close = 100.0 if k < 5 else 100.0 * (1 + i * 0.001)
            rows.append((d, close))
        closes_by_code[code] = rows

    loader = _make_daily_loader(closes_by_code)
    ic = compute_factor_ic(
        store, loader, "trend", end_date, lookback_days=60, forward_days=5
    )
    assert ic is not None
    assert ic.sample_size >= 30
    assert ic.ic_value > 0.95
    assert ic.is_significant


def test_compute_factor_ic_random_factor_low(
    store: FactorHistoryStore,
) -> None:
    """随机因子 vs 随机收益 → |IC| 应接近 0（< 0.3 容忍噪声）。"""
    rng = np.random.default_rng(42)
    end_date = date(2026, 4, 30)
    base_date = end_date - timedelta(days=30)

    closes_by_code: dict[str, list[tuple[str, float]]] = {}
    n = 60
    for i in range(n):
        code = f"{600000 + i:06d}"
        factor_val = float(rng.normal(0, 1))
        store.record_score(
            base_date.strftime("%Y-%m-%d"),
            code,
            _FakeScore(50.0, {"trend": factor_val}),
        )
        future_ret = float(rng.normal(0, 0.02))
        rows = []
        for k in range(10):
            d = (base_date + timedelta(days=k)).strftime("%Y-%m-%d")
            close = 100.0 if k < 5 else 100.0 * (1 + future_ret)
            rows.append((d, close))
        closes_by_code[code] = rows

    loader = _make_daily_loader(closes_by_code)
    ic = compute_factor_ic(
        store, loader, "trend", end_date, lookback_days=60, forward_days=5
    )
    assert ic is not None
    assert abs(ic.ic_value) < 0.3, f"random IC 应接近 0，实际 {ic.ic_value}"


def test_compute_factor_ic_returns_none_for_small_sample(
    store: FactorHistoryStore,
) -> None:
    end_date = date(2026, 4, 30)
    base = end_date - timedelta(days=10)
    for i in range(5):
        code = f"{600000 + i:06d}"
        store.record_score(
            base.strftime("%Y-%m-%d"),
            code,
            _FakeScore(50.0, {"trend": float(i)}),
        )
    loader = _make_daily_loader({})  # 没数据 → forward_return None
    assert (
        compute_factor_ic(store, loader, "trend", end_date) is None
    )


def test_compute_factor_ic_returns_none_when_no_history(
    store: FactorHistoryStore,
) -> None:
    loader = _make_daily_loader({})
    assert (
        compute_factor_ic(store, loader, "trend", date(2026, 4, 30)) is None
    )


# ---------------------------------------------------------------------- #
# detect_failing_factors
# ---------------------------------------------------------------------- #
def test_detect_failing_three_consecutive_months_below_threshold() -> None:
    history = {
        "trend": [0.05, 0.04, 0.06],     # healthy
        "momentum": [0.05, 0.01, 0.005, 0.001],  # 连续 3 个月 < 0.02
        "rsi": [0.001, 0.05, 0.001],     # 不连续
    }
    failing = detect_failing_factors(history, threshold=0.02, consecutive_months=3)
    assert failing == ["momentum"]


def test_detect_failing_short_history_skipped() -> None:
    history = {"trend": [0.001, 0.001]}  # 只有 2 个月
    assert detect_failing_factors(history, consecutive_months=3) == []


def test_detect_failing_handles_negative_ic() -> None:
    history = {"bad": [-0.01, -0.005, 0.001]}
    failing = detect_failing_factors(history)
    assert failing == ["bad"]


# ---------------------------------------------------------------------- #
# auto_adjust_weights
# ---------------------------------------------------------------------- #
def test_auto_adjust_weights_strong_factor_gets_more() -> None:
    current = {
        "trend": 35.0,
        "momentum": 25.0,
        "rsi": 10.0,
        "volume": 10.0,
        "bias": 10.0,
        "structure": 10.0,
    }
    rolling = {
        "trend": [0.10] * 5,        # 强 IC
        "momentum": [0.05] * 5,     # 中等
        "rsi": [0.001] * 5,         # 弱
        "volume": [0.001] * 5,
        "bias": [0.001] * 5,
        "structure": [0.001] * 5,
    }
    new = auto_adjust_weights(current, rolling, floor_pct=5.0)
    assert sum(new.values()) == pytest.approx(100.0, abs=1e-3)
    # trend 应远高于其它弱因子
    assert new["trend"] > new["rsi"]
    assert new["trend"] > new["volume"]
    # 弱因子应触底（≈ floor 5%）
    assert new["rsi"] == pytest.approx(5.0, abs=1.0)
    # 强因子 trend 应大于初始 35（因为 IC 高一倍）
    assert new["trend"] > 30.0


def test_auto_adjust_weights_with_zero_ic_distributes_evenly() -> None:
    current = {"a": 50.0, "b": 50.0}
    new = auto_adjust_weights(current, {"a": [], "b": []}, floor_pct=10.0)
    assert sum(new.values()) == pytest.approx(100.0, abs=1e-3)
    # 全 0 IC → floor + 平均剩余
    assert new["a"] == pytest.approx(50.0, abs=0.01)
    assert new["b"] == pytest.approx(50.0, abs=0.01)


def test_auto_adjust_weights_respects_floor() -> None:
    current = {"strong": 50.0, "weak": 50.0}
    rolling = {"strong": [0.5] * 3, "weak": [0.0] * 3}
    new = auto_adjust_weights(current, rolling, floor_pct=10.0)
    assert new["weak"] == pytest.approx(10.0, abs=0.01)
    assert new["strong"] == pytest.approx(90.0, abs=0.01)


def test_auto_adjust_weights_rejects_invalid_floor() -> None:
    with pytest.raises(ValueError):
        auto_adjust_weights({"a": 50.0, "b": 50.0}, {}, floor_pct=60.0)
    with pytest.raises(ValueError):
        auto_adjust_weights({"a": 100.0}, {}, floor_pct=-1.0)


# ---------------------------------------------------------------------- #
# main 端到端
# ---------------------------------------------------------------------- #
def test_main_writes_report_and_history(
    store: FactorHistoryStore, tmp_path: Path
) -> None:
    end_date = date(2026, 4, 30)
    base = end_date - timedelta(days=30)
    # 给两个因子 30 个样本，构造 trend 强 IC、rsi 噪声
    closes_by_code: dict[str, list[tuple[str, float]]] = {}
    for i in range(35):
        code = f"{600000 + i:06d}"
        # trend 完美预测，rsi 随机
        store.record_score(
            base.strftime("%Y-%m-%d"),
            code,
            _FakeScore(
                50.0,
                {
                    "trend": float(i),
                    "momentum": float(i),
                    "rsi": float((i * 7) % 10),
                    "volume": float(i % 5),
                    "bias": float(i % 3),
                    "structure": float(i % 2),
                },
            ),
        )
        rows = []
        for k in range(10):
            d = (base + timedelta(days=k)).strftime("%Y-%m-%d")
            close = 100.0 if k < 5 else 100.0 * (1 + i * 0.001)
            rows.append((d, close))
        closes_by_code[code] = rows

    loader = _make_daily_loader(closes_by_code)
    reports_dir = tmp_path / "ic_reports"
    history_path = reports_dir / "_history.json"

    sent: list[tuple[str, str]] = []

    def _fake_sender(title: str, body: str) -> bool:
        sent.append((title, body))
        return True

    result = ic_main(
        period_end=end_date,
        push=True,
        factor_history_store=store,
        daily_data_loader=loader,
        reports_dir=reports_dir,
        history_index_path=history_path,
        feishu_sender=_fake_sender,
    )

    assert result.period_label == "2026-04"
    assert "trend" in result.reports
    # trend 完美预测 → healthy
    trend_rep = result.reports["trend"]
    assert trend_rep.ic_30d is not None
    assert trend_rep.ic_30d.is_significant
    assert trend_rep.status == "healthy"

    # 文件落盘
    out_file = reports_dir / "2026-04.json"
    assert out_file.exists()
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["period_label"] == "2026-04"
    assert "summary_md" in payload

    # history index
    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert isinstance(history, list)
    assert history[-1]["period_label"] == "2026-04"

    # 推送被调用
    assert len(sent) == 1
    assert "IC" in sent[0][0]


def test_main_no_push_skips_sender(
    store: FactorHistoryStore, tmp_path: Path
) -> None:
    sent: list[Any] = []

    def _sender(title: str, body: str) -> bool:
        sent.append((title, body))
        return True

    result = ic_main(
        period_end=date(2026, 4, 30),
        push=False,
        factor_history_store=store,
        daily_data_loader=_make_daily_loader({}),
        reports_dir=tmp_path / "ic_reports",
        history_index_path=tmp_path / "ic_reports" / "_history.json",
        feishu_sender=_sender,
    )
    assert sent == []
    # 即便没数据，仍应生成空报告文件
    out = tmp_path / "ic_reports" / "2026-04.json"
    assert out.exists()
    assert result.failing_factors == []


def test_main_propagates_failing_status_after_three_months(
    store: FactorHistoryStore, tmp_path: Path
) -> None:
    """构造历史 history.json：trend 连续 3 月 |IC|<0.02 → 当月 failing。"""
    reports_dir = tmp_path / "ic_reports"
    reports_dir.mkdir(parents=True)
    history_path = reports_dir / "_history.json"
    history_path.write_text(
        json.dumps(
            [
                {
                    "period_label": "2026-01",
                    "reports": {
                        "trend": {
                            "ic_60d": {
                                "ic_value": 0.001,
                                "sample_size": 50,
                                "is_significant": False,
                                "factor_name": "trend",
                                "period": "60d",
                            }
                        }
                    },
                },
                {
                    "period_label": "2026-02",
                    "reports": {
                        "trend": {
                            "ic_60d": {
                                "ic_value": 0.001,
                                "sample_size": 50,
                                "is_significant": False,
                                "factor_name": "trend",
                                "period": "60d",
                            }
                        }
                    },
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 当月 trend 也是噪声（|IC|<0.02）→ 累计 3 个月失效
    end_date = date(2026, 3, 31)
    base = end_date - timedelta(days=20)
    for i in range(35):
        code = f"{600000 + i:06d}"
        store.record_score(
            base.strftime("%Y-%m-%d"),
            code,
            _FakeScore(
                50.0,
                {
                    "trend": float(i),
                    "momentum": 50.0,
                    "rsi": 50.0,
                    "volume": 50.0,
                    "bias": 50.0,
                    "structure": 50.0,
                },
            ),
        )
    # 让所有 code 的 5 日收益完全相同 → IC 严格为 0（spearmanr 返回 nan，
    # spearman_ic 兜底为 0.0，绝对小于阈值 0.02）
    loader = _make_daily_loader(
        {
            f"{600000 + i:06d}": [
                (
                    (base + timedelta(days=k)).strftime("%Y-%m-%d"),
                    100.0 if k < 5 else 101.0,
                )
                for k in range(10)
            ]
            for i in range(35)
        }
    )

    result = ic_main(
        period_end=end_date,
        push=False,
        factor_history_store=store,
        daily_data_loader=loader,
        reports_dir=reports_dir,
        history_index_path=history_path,
        feishu_sender=lambda *_a, **_k: True,
    )
    trend_rep = result.reports["trend"]
    assert trend_rep.consecutive_failing_months >= 3
    assert trend_rep.status == "failing"
    assert "trend" in result.failing_factors
