"""test_storage — SQLite 入库单测。

覆盖 oracle 要求的字段：
- stocks.main_business（v0.1 留空）
- stock_concept.snapshot_date
- ai_score.keyword_version
"""

import json
from pathlib import Path

import pandas as pd
import pytest

from src.data import storage


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "test.db"
    s = storage.Storage(db)
    s.init_schema()
    return s


def test_init_schema_idempotent(store):
    """重复调用 init_schema 不报错。"""
    store.init_schema()
    store.init_schema()
    # 验证表已建
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        table_names = {r["name"] for r in rows}
    assert {"stocks", "stock_concept", "daily_quote", "financials", "ai_score"} <= table_names


def test_upsert_stocks_writes_main_business(store):
    """oracle：main_business 字段存在且可写。"""
    df = pd.DataFrame({
        "ts_code": ["688256.SH"],
        "name": ["寒武纪"],
        "industry": ["半导体"],
        "list_date": ["20200720"],
        "is_active": [1],
        "market": ["科创板"],
        "main_business": [None],  # v0.1 留空
    })
    n = store.upsert_stocks(df)
    assert n == 1
    df_read = store.read_active_stocks()
    assert len(df_read) == 1
    assert "main_business" in df_read.columns
    assert df_read["main_business"].iloc[0] is None


def test_upsert_stock_concept_snapshot_date(store):
    """oracle ADR-006：snapshot_date 自动填到今天。"""
    df = pd.DataFrame({
        "ts_code": ["688256.SH"],
        "concept": ["人工智能"],
    })
    n = store.upsert_stock_concept(df)
    assert n == 1
    df_read = store.read_stock_concept()
    assert len(df_read) == 1
    assert df_read["snapshot_date"].iloc[0] is not None
    assert len(df_read["snapshot_date"].iloc[0]) == 8  # YYYYMMDD


def test_upsert_ai_score_keyword_version(store):
    """oracle 必须修复 #4：keyword_version 字段必填。"""
    df = pd.DataFrame({
        "ts_code": ["688256.SH"],
        "score": [85],
        "layer": ["算力"],
        "detail": [json.dumps({"x": 1})],
        "keyword_version": ["1.0.0 (abc123def456)"],
        "snapshot_date": ["20241201"],
        "scored_at": ["2024-12-01T00:00:00Z"],
    })
    n = store.upsert_ai_score(df)
    assert n == 1
    df_read = store.read_ai_score()
    assert df_read["keyword_version"].iloc[0] == "1.0.0 (abc123def456)"


def test_read_active_stocks_filters_inactive(store):
    """is_active=0 的不返回。"""
    df = pd.DataFrame({
        "ts_code": ["A.SH", "B.SH"],
        "name": ["A", "B"],
        "is_active": [1, 0],
    })
    store.upsert_stocks(df)
    out = store.read_active_stocks()
    assert len(out) == 1
    assert out["ts_code"].iloc[0] == "A.SH"