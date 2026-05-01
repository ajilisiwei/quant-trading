"""broker.config_loader 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from broker import config_loader as bcl
from broker.paper import DEFAULT_COMMISSION, DEFAULT_INITIAL_CASH

pytestmark = pytest.mark.unit


class TestLoadPaperBrokerConfig:
    def test_missing_file_returns_default(self, tmp_path: Path) -> None:
        cfg = bcl.load_paper_broker_config(tmp_path / "missing.yaml")
        assert cfg.db_path == bcl.DEFAULT_DB_PATH
        assert cfg.initial_cash == DEFAULT_INITIAL_CASH
        assert cfg.commission == DEFAULT_COMMISSION

    def test_loads_full_config(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text(
            "broker:\n"
            "  paper:\n"
            f'    db_path: "{tmp_path}/test.db"\n'
            "    initial_cash: 50000\n"
            "    commission: 0.0005\n",
            encoding="utf-8",
        )
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.db_path == tmp_path / "test.db"
        assert cfg.initial_cash == 50_000
        assert cfg.commission == 0.0005

    def test_relative_db_path_resolved(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text(
            'broker:\n  paper:\n    db_path: "data/x.db"\n',
            encoding="utf-8",
        )
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.db_path.is_absolute()
        assert cfg.db_path.name == "x.db"

    def test_invalid_commission_falls_back(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text(
            "broker:\n  paper:\n    commission: 5\n",  # > 1，非法
            encoding="utf-8",
        )
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.commission == DEFAULT_COMMISSION

    def test_negative_initial_cash_falls_back(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text(
            "broker:\n  paper:\n    initial_cash: -1000\n",
            encoding="utf-8",
        )
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.initial_cash == DEFAULT_INITIAL_CASH

    def test_invalid_yaml_falls_back(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text("::not yaml::\n", encoding="utf-8")
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.initial_cash == DEFAULT_INITIAL_CASH

    def test_no_broker_section(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text("other: 1\n", encoding="utf-8")
        cfg = bcl.load_paper_broker_config(cfg_file)
        assert cfg.initial_cash == DEFAULT_INITIAL_CASH


class TestOpenPaperBroker:
    def test_returns_working_broker(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "c.yaml"
        cfg_file.write_text(
            "broker:\n"
            "  paper:\n"
            f'    db_path: "{tmp_path}/x.db"\n'
            "    initial_cash: 30000\n",
            encoding="utf-8",
        )
        b = bcl.open_paper_broker(cfg_file)
        assert b.get_cash() == pytest.approx(30_000)
