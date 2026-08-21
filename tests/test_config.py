"""test_config — 配置模块单测。

覆盖核心约束：不硬编码 token，从环境变量读。
"""

import os
from pathlib import Path

import pytest

from src import config


def test_config_has_no_token_when_env_unset(monkeypatch, tmp_path):
    """未设置 TUSHARE_TOKEN 时 has_tushare_token=False，不报错。"""
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    monkeypatch.setenv("QUANT_DB_PATH", str(tmp_path / "test.db"))
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.tushare_token is None
    assert cfg.has_tushare_token is False


def test_config_reads_token_from_env(monkeypatch, tmp_path):
    """设置环境变量后能读到。"""
    monkeypatch.setenv("TUSHARE_TOKEN", "test_token_123")
    monkeypatch.setenv("QUANT_DB_PATH", str(tmp_path / "test.db"))
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.tushare_token == "test_token_123"
    assert cfg.has_tushare_token is True


def test_config_db_path_default(monkeypatch, tmp_path):
    """未设置 QUANT_DB_PATH 时使用默认路径。"""
    monkeypatch.delenv("QUANT_DB_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.db_path.name == "quant.db"


def test_config_db_path_from_env(monkeypatch, tmp_path):
    """QUANT_DB_PATH 环境变量生效。"""
    custom_path = tmp_path / "custom.db"
    monkeypatch.setenv("QUANT_DB_PATH", str(custom_path))
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.db_path == custom_path


def test_config_singleton(monkeypatch):
    """get_config 单例。"""
    monkeypatch.setenv("TUSHARE_TOKEN", "abc")
    config.get_config.cache_clear()
    c1 = config.get_config()
    c2 = config.get_config()
    assert c1 is c2


def test_config_rate_limit_default(monkeypatch):
    """未设置 TUSHARE_RATE_LIMIT 时默认值 200。"""
    monkeypatch.delenv("TUSHARE_RATE_LIMIT", raising=False)
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.rate_limit_per_min == 200


def test_config_rate_limit_invalid_falls_back(monkeypatch):
    """非数字 TUSHARE_RATE_LIMIT 时回退到默认。"""
    monkeypatch.setenv("TUSHARE_RATE_LIMIT", "not-a-number")
    config.get_config.cache_clear()
    cfg = config.get_config()
    assert cfg.rate_limit_per_min == 200