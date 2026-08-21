"""test_fetcher — Tushare fetcher 单测。

Tushare 1.4.29 API 变更验证：
- concept 接口必须传 trade_date
- concept_detail 已弃用，改名 concept_cons
- 返回字段：con_code（股票代码）、con_name（股票名）、con_weight
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest

from src.data import fetcher


# ---------- Fixtures ----------

@pytest.fixture
def mock_pro_api():
    """构造 mock tushare pro api，覆盖本模块用到的所有方法。"""
    api = MagicMock()
    api.stock_basic.return_value = pd.DataFrame({
        "ts_code": ["688256.SH", "000001.SZ"],
        "symbol": ["688256", "000001"],
        "name": ["寒武纪", "平安银行"],
        "area": ["上海", "深圳"],
        "industry": ["半导体", "银行"],
        "list_date": ["20200720", "19910403"],
    })
    api.concept.return_value = pd.DataFrame({
        "ts_code": ["800027.TS", "800081.TS", "800142.TS", "800999.TS"],
        "name": ["AI大模型", "汽车芯片", "算力芯片", "猪肉概念"],
    })
    api.concept_cons.return_value = pd.DataFrame({
        "ts_code": ["800027.TS", "800027.TS", "800027.TS"],
        "con_code": ["000034.SZ", "000409.SZ", "000977.SZ"],
        "con_name": ["神州数码", "云鼎科技", "浪潮信息"],
        "con_weight": [1.0, 1.0, 1.0],
    })
    return api


@pytest.fixture
def fet(mock_pro_api, monkeypatch):
    """构造带 mock pro api 的 fetcher，绕开 tushare 真实导入。"""
    def fake_init(token):
        return mock_pro_api
    monkeypatch.setattr(fetcher.TushareFetcher, "_init_client", staticmethod(fake_init))
    return fetcher.TushareFetcher(token="test_token_xxx", retry_times=2, sleep_sec=0)


# ---------- concept 接口必须传 trade_date ----------

def test_fetch_concepts_requires_trade_date(mock_pro_api, monkeypatch):
    """pro.concept 必须接收 trade_date 参数。"""
    def fake_init(token):
        return mock_pro_api
    monkeypatch.setattr(fetcher.TushareFetcher, "_init_client", staticmethod(fake_init))
    fet = fetcher.TushareFetcher(token="t", retry_times=1, sleep_sec=0)

    fet.fetch_concepts(trade_date="20240820")

    mock_pro_api.concept.assert_called_once()
    kwargs = mock_pro_api.concept.call_args.kwargs
    assert kwargs.get("trade_date") == "20240820", (
        f"pro.concept 必须传 trade_date；实际调用参数：{mock_pro_api.concept.call_args}"
    )


def test_fetch_concepts_returns_expected_columns(fet):
    """返回字段：ts_code, name（不再是旧的 code/name/src）。"""
    df = fet.fetch_concepts(trade_date="20240820")
    assert list(df.columns) == ["ts_code", "name"]
    assert len(df) == 4


def test_fetch_concepts_handles_empty_response(fet, mock_pro_api):
    """节假日返回空 DataFrame 时不报错。"""
    mock_pro_api.concept.return_value = pd.DataFrame()
    df = fet.fetch_concepts(trade_date="20990101")
    assert df.empty
    assert list(df.columns) == ["ts_code", "name"]


# ---------- concept_cons 接口（新接口名） ----------

def test_fetch_concept_constituents_uses_new_api(mock_pro_api, monkeypatch):
    """旧 concept_detail 已弃用；v0.1.2 必须调 concept_cons。"""
    def fake_init(token):
        return mock_pro_api
    monkeypatch.setattr(fetcher.TushareFetcher, "_init_client", staticmethod(fake_init))
    fet = fetcher.TushareFetcher(token="t", retry_times=1, sleep_sec=0)

    fet.fetch_concept_constituents(trade_date="20240820", concept_code="800027.TS")

    # 必须调用 concept_cons，绝不能调用 concept_detail
    mock_pro_api.concept_cons.assert_called_once()
    assert not mock_pro_api.concept_detail.called, "旧接口 concept_detail 不应再被调用"

    kwargs = mock_pro_api.concept_cons.call_args.kwargs
    assert kwargs.get("trade_date") == "20240820"
    assert kwargs.get("concept_code") == "800027.TS"


def test_fetch_concept_constituents_returns_new_columns(fet):
    """Tushare 1.4.29 concept_cons 返回字段：ts_code, con_code, con_name, con_weight。"""
    df = fet.fetch_concept_constituents(trade_date="20240820", concept_code="800027.TS")
    assert "con_code" in df.columns
    assert "con_name" in df.columns
    assert "con_weight" in df.columns
    assert "ts_code" in df.columns  # 仍存在，但含义是「概念代码」
    assert len(df) == 3
    # con_code 才是股票代码
    assert list(df["con_code"]) == ["000034.SZ", "000409.SZ", "000977.SZ"]
    # con_name 是股票名
    assert list(df["con_name"]) == ["神州数码", "云鼎科技", "浪潮信息"]


def test_fetch_concept_constituents_handles_empty(fet, mock_pro_api):
    """空成分股（概念刚被移除等）时返回正确列的空 DataFrame。"""
    mock_pro_api.concept_cons.return_value = pd.DataFrame()
    df = fet.fetch_concept_constituents(trade_date="20990101", concept_code="X")
    assert df.empty
    assert {"ts_code", "con_code", "con_name", "con_weight"} >= set(df.columns)


# ---------- resolve_trade_date ----------

def test_resolve_trade_date_picks_first_non_empty(fet, mock_pro_api):
    """从今天往回回溯，最多 3 天，取第一个非空返回。"""
    # 让 offset=2 那天返回空，offset=1 那天有数据
    def fake_concept(trade_date):
        if trade_date == "20240101":  # offset=0 today
            return pd.DataFrame()  # empty
        if trade_date == "20231231":  # offset=1
            return pd.DataFrame({"ts_code": ["X"], "name": ["Y"]})  # non-empty
        return pd.DataFrame()

    mock_pro_api.concept.side_effect = fake_concept

    fixed_today = datetime(2024, 1, 1, 12, 0, 0)
    chosen = fetcher.resolve_trade_date(fet, today=fixed_today)
    assert chosen == "20231231"


def test_resolve_trade_date_returns_none_when_all_empty(fet, mock_pro_api):
    """3 天内全部空（极端情况）→ 返回 None，不抛异常。"""
    mock_pro_api.concept.return_value = pd.DataFrame()
    fixed_today = datetime(2024, 1, 1, 12, 0, 0)
    chosen = fetcher.resolve_trade_date(fet, today=fixed_today)
    assert chosen is None


def test_resolve_trade_date_returns_today_when_data_exists(fet, mock_pro_api):
    """今天就有数据时直接返回今天。"""
    mock_pro_api.concept.return_value = pd.DataFrame({"ts_code": ["X"], "name": ["Y"]})
    fixed_today = datetime(2024, 1, 1, 12, 0, 0)
    chosen = fetcher.resolve_trade_date(fet, today=fixed_today)
    assert chosen == "20240101"
    assert mock_pro_api.concept.call_count == 1


# ---------- 旧字段名不应再出现 ----------

def test_no_old_field_names_in_fetcher():
    """fetcher.py 代码体中不应再出现 `pro.concept_detail` 调用或 `concept_detail=` 参数。

    （docstring 中的描述性提及是允许的——目的是记录旧接口变更，不是调用它。）
    """
    import inspect
    import re

    src = inspect.getsource(fetcher)

    # 1. 去掉所有模块/类/方法 docstring（首尾紧跟 """ 的整段）
    stripped = re.sub(r'"""[\s\S]*?"""', '', src)

    # 2. 代码体中不应有 pro.concept_detail 或 concept_detail= 关键字调用
    assert "concept_detail" not in stripped, (
        "旧接口 concept_detail 已弃用；请改用 concept_cons"
    )

    # 3. 新接口调用必须出现
    assert "concept_cons" in stripped
    assert "concept_code=" in stripped


def test_module_docstring_documents_api_changes():
    """模块 docstring 应记录 Tushare 1.4.29 API 变更。"""
    import inspect

    src = inspect.getsource(fetcher)
    assert "Tushare 1.4.29" in src
    assert "trade_date" in src
    assert "concept_cons" in src
    assert "concept_detail" in src  # 应提到旧接口被替换