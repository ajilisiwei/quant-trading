"""config.settings 单元测试."""

from __future__ import annotations

from pathlib import Path

import pytest

from config.settings import (
    ENV_PREFIX,
    Settings,
    _coerce,
    get_settings,
)
import config.settings as settings_mod


pytestmark = pytest.mark.unit


class TestCoerce:
    """``_coerce`` 类型转换辅助函数."""

    def test_int(self) -> None:
        assert _coerce("42", "int") == 42
        assert _coerce(42, "int") == 42

    def test_float(self) -> None:
        assert _coerce("1.5", "float") == 1.5

    def test_bool_truthy(self) -> None:
        assert _coerce("true", "bool") is True
        assert _coerce("1", "bool") is True
        assert _coerce("YES", "bool") is True
        assert _coerce(True, "bool") is True

    def test_bool_falsy(self) -> None:
        assert _coerce("false", "bool") is False
        assert _coerce("0", "bool") is False
        assert _coerce(False, "bool") is False

    def test_path(self) -> None:
        out = _coerce("/tmp/foo", "Path")
        assert isinstance(out, Path)
        assert str(out).endswith("/tmp/foo") or out.name == "foo"

    def test_optional_str_empty_to_none(self) -> None:
        assert _coerce("", "str | None") is None
        assert _coerce("null", "Optional[str]") is None
        assert _coerce("None", "str | None") is None

    def test_optional_str_keeps_value(self) -> None:
        assert _coerce("http://x", "str | None") == "http://x"


class TestSettingsFromEnv:
    """``Settings.from_env`` 行为."""

    def test_default_values(self) -> None:
        s = Settings.from_env()
        assert s.akshare_timeout == 30
        assert s.akshare_max_retries == 3
        assert s.proxy is None
        assert s.log_level == "INFO"

    def test_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(f"{ENV_PREFIX}AKSHARE_TIMEOUT", "60")
        monkeypatch.setenv(f"{ENV_PREFIX}MAX_WORKERS", "8")
        monkeypatch.setenv(f"{ENV_PREFIX}LOG_LEVEL", "DEBUG")
        s = Settings.from_env()
        assert s.akshare_timeout == 60
        assert s.max_workers == 8
        assert s.log_level == "DEBUG"


class TestSettingsFromYaml:
    """``Settings.from_yaml`` 行为."""

    def test_loads_yaml(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("akshare_timeout: 99\nmax_workers: 12\n", encoding="utf-8")
        s = Settings.from_yaml(cfg)
        assert s.akshare_timeout == 99
        assert s.max_workers == 12

    def test_unknown_keys_ignored(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("not_a_field: 1\nakshare_timeout: 7\n", encoding="utf-8")
        s = Settings.from_yaml(cfg)
        assert s.akshare_timeout == 7

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            Settings.from_yaml(tmp_path / "missing.yaml")

    def test_non_dict_root_raises(self, tmp_path: Path) -> None:
        cfg = tmp_path / "c.yaml"
        cfg.write_text("- 1\n- 2\n", encoding="utf-8")
        with pytest.raises(ValueError):
            Settings.from_yaml(cfg)


class TestGetSettings:
    """``get_settings`` 单例缓存与 reload 语义."""

    def test_singleton(self, isolated_data_dir: Path) -> None:
        a = get_settings()
        b = get_settings()
        assert a is b

    def test_reload(
        self,
        monkeypatch: pytest.MonkeyPatch,
        isolated_data_dir: Path,
    ) -> None:
        first = get_settings()
        monkeypatch.setenv(f"{ENV_PREFIX}AKSHARE_TIMEOUT", "77")
        settings_mod._cached = None  # 模拟 reload 行为
        second = get_settings(reload=True)
        assert second.akshare_timeout == 77
        assert first is not second

    def test_ensure_dirs_creates_subdirs(self, isolated_data_dir: Path) -> None:
        get_settings()
        assert (isolated_data_dir / "daily").is_dir()
        assert (isolated_data_dir / "stock_list").is_dir()
