"""test_cleaner — 数据清洗单测。

覆盖 oracle 必须修复项中的空值/类型转换场景。
"""

import numpy as np
import pandas as pd
import pytest

from src.data import cleaner


def test_clean_stocks_basic():
    """正常输入：ts_code 标准化、字段补齐。"""
    raw = pd.DataFrame({
        "ts_code": [" 688256.SH ", "300750.SZ", "000001.SZ"],
        "name": ["寒武纪", "宁德时代", "平安银行"],
        "industry": ["半导体", "电池", "银行"],
        "list_date": ["20200720", "20180611", "19910403"],
    })
    out = cleaner.clean_stocks(raw)
    assert len(out) == 3
    assert list(out["ts_code"]) == ["688256.SH", "300750.SZ", "000001.SZ"]
    # market 推断
    assert out.loc[out["ts_code"] == "688256.SH", "market"].iloc[0] == "科创板"
    assert out.loc[out["ts_code"] == "300750.SZ", "market"].iloc[0] == "创业板"
    # 日期标准化
    assert out.loc[out["ts_code"] == "688256.SH", "list_date"].iloc[0] == "20200720"
    # main_business 留空
    assert out["main_business"].isna().all()


def test_clean_stocks_empty():
    """空 DataFrame 不报错，返回正确列。"""
    out = cleaner.clean_stocks(pd.DataFrame())
    expected = ["ts_code", "name", "industry", "list_date", "is_active", "market", "main_business"]
    assert list(out.columns) == expected
    assert len(out) == 0


def test_clean_stocks_missing_ts_code():
    """缺少 ts_code 抛 ValueError。"""
    raw = pd.DataFrame({"name": ["x"]})
    with pytest.raises(ValueError):
        cleaner.clean_stocks(raw)


def test_clean_stocks_drop_invalid_ts_code():
    """空字符串 / None 的 ts_code 被丢弃。"""
    raw = pd.DataFrame({
        "ts_code": ["688256.SH", None, ""],
        "name": ["a", "b", "c"],
    })
    out = cleaner.clean_stocks(raw)
    assert len(out) == 1


def test_normalize_date_formats():
    """多种日期格式都应被标准化为 YYYYMMDD。"""
    s = pd.Series(["2020-07-20", "2020/07/20", "20200720", None, np.nan, "invalid"])
    out = cleaner._normalize_date(s)
    assert out.iloc[0] == "20200720"
    assert out.iloc[1] == "20200720"
    assert out.iloc[2] == "20200720"
    # None / NaN 应被识别为缺失（object dtype 下 pd.isna 更稳）
    assert pd.isna(out.iloc[3])
    assert pd.isna(out.iloc[4])
    assert pd.isna(out.iloc[5])  # 无法解析


def test_infer_market():
    """按 ts_code 前缀推断板块。"""
    assert cleaner._infer_market("688256.SH") == "科创板"
    assert cleaner._infer_market("600519.SH") == "主板(沪)"
    assert cleaner._infer_market("300750.SZ") == "创业板"
    assert cleaner._infer_market("000001.SZ") == "主板/中小板(深)"
    assert cleaner._infer_market("830799.BJ") == "北交所"
    assert cleaner._infer_market("") is None


def test_clean_stock_concept_dedup():
    """concept 重复行被去重。"""
    raw = pd.DataFrame({
        "ts_code": ["688256.SH", "688256.SH", "300750.SZ"],
        "concept": ["人工智能", "人工智能", "新能源"],
    })
    out = cleaner.clean_stock_concept(raw)
    assert len(out) == 2
    # case-insensitive / 大小写归一化
    raw2 = pd.DataFrame({
        "ts_code": ["688256.SH ", " 688256.SH"],
        "concept": ["人工智能", "算力"],
    })
    out2 = cleaner.clean_stock_concept(raw2)
    assert len(out2) == 2
    assert "688256.SH" in out2["ts_code"].values