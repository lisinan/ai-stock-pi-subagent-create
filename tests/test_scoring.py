"""test_scoring — AI 含量评分单测。

oracle 必须修复 #1：v0.1 只保留 2 个维度（概念归属 60% + 层级 40%）。
oracle 必须修复 #3：同输入跑两遍分数必须一致（可复现性）。
oracle 必须修复 #4：词库版本化（describe() 包含 SHA256）。
"""

import json
from pathlib import Path

import pandas as pd
import pytest

from src.industry import chain, scoring


@pytest.fixture
def lib():
    return scoring.load_keywords()


def test_load_keywords_locked(tmp_path):
    """词库版本字段非空、SHA256 稳定。"""
    lib1 = scoring.load_keywords()
    lib2 = scoring.load_keywords()
    assert lib1.version == lib2.version
    assert lib1.sha256 == lib2.sha256
    assert len(lib1.sha256) == 64
    # describe 包含版本号 + 哈希前缀
    desc = lib1.describe()
    assert lib1.version in desc
    assert lib1.sha256[:12] in desc


def test_score_stock_with_ai_concept_and_layer(lib):
    """核心概念 + 算力层 → 总分高。"""
    result = scoring.score_stock(
        "688256.SH",
        concepts={"人工智能", "GPU", "芯片"},
        layer="算力",
        lib=lib,
    )
    # 概念归属 100 * 0.6 + 层级 100 * 0.4 = 100
    assert result["score"] == 100
    detail = json.loads(result["detail"])
    assert detail["concept"]["concept_score"] == 100.0
    assert detail["layer"]["layer_score"] == 100.0


def test_score_stock_only_peripheral_concept(lib):
    """v0.1.3：只命中边缘概念 → 50 * 0.6 + 0 = 30。
    「云计算」已被移除出 yaml 边缘词（与 LAYER_RULES 基础设施重叠）。
    改用「数字化转型」覆盖本测试场景。
    """
    result = scoring.score_stock(
        "000001.SZ",
        concepts={"数字化转型"},
        layer=None,
        lib=lib,
    )
    # 50 * 0.6 = 30
    assert result["score"] == 30


def test_score_stock_no_match(lib):
    """无 AI 概念 + 无层级 → 0 分。"""
    result = scoring.score_stock(
        "000001.SZ",
        concepts={"银行", "保险"},
        layer=None,
        lib=lib,
    )
    assert result["score"] == 0


def test_score_stock_reproducibility(lib):
    """oracle 必须修复 #3：同输入跑两遍分数完全一致。"""
    args = ("688256.SH", {"人工智能", "GPU"}, "算力", lib)
    r1 = scoring.score_stock(*args)
    r2 = scoring.score_stock(*args)
    assert r1["score"] == r2["score"]
    assert r1["detail"] == r2["detail"]


def test_score_dataframe_batch(lib):
    """批量评分：3 家公司分别拿到不同分数。"""
    stocks = pd.DataFrame({"ts_code": ["A", "B", "C"]})
    # v0.1.3：「云计算」已从 yaml 边缘词移除（与 LAYER_RULES 基础设施重叠），改用「数字化转型」
    concepts = pd.DataFrame({
        "ts_code": ["A", "A", "B", "C"],
        "concept": ["人工智能", "GPU", "数字化转型", "银行"],
    })
    out = scoring.score_dataframe(stocks, concepts, lib)
    assert len(out) == 3
    # A: 核心概念「人工智能」命中 + 算力层（GPU 子串） → 100*0.6 + 100*0.4 = 100
    # B: 边缘概念「数字化转型」命中 + layer=None → 50*0.6 + 0 = 30
    # C: 无 AI 命中 → 0
    row_a = out[out["ts_code"] == "A"].iloc[0]
    row_b = out[out["ts_code"] == "B"].iloc[0]
    row_c = out[out["ts_code"] == "C"].iloc[0]
    assert int(row_a["score"]) == 100
    assert int(row_b["score"]) == 30  # 50*0.6 = 30（无 layer）
    assert int(row_c["score"]) == 0
    # keyword_version 字段已填
    assert "keyword_version" in out.columns
    assert lib.describe() in row_a["keyword_version"]


def test_score_dataframe_layer_orthogonal(lib):
    """oracle 必须修复 #3：层级与概念归属数据来源应分离。

    此处验证 LAYER_RULES 的优先级（算力 > 模型 > 应用 > 数据 > 基础设施）。
    """
    # 同时包含「算力」+「应用」概念，应该归到「算力」
    layer = chain.assign_layer({"算力", "机器人"})
    assert layer == "算力"
    # 仅含「机器人」→ 应用层
    assert chain.assign_layer({"机器人"}) == "应用"
    # 仅含「数据中心」→ 基础设施
    assert chain.assign_layer({"数据中心"}) == "基础设施"


def test_score_dataframe_normalization_total_in_range(lib):
    """总分恒在 [0, 100]。"""
    stocks = pd.DataFrame({"ts_code": list("ABCDEF")})
    concepts = pd.DataFrame({
        "ts_code": ["A", "B", "C", "D", "E", "F"],
        "concept": ["人工智能", "云计算", "银行", "机器人", "IDC", "算力"],
    })
    out = scoring.score_dataframe(stocks, concepts, lib)
    for s in out["score"]:
        assert 0 <= s <= 100


def test_score_dataframe_with_no_concepts(lib):
    """无概念库时所有股票归 0，不报错。"""
    stocks = pd.DataFrame({"ts_code": ["A", "B"]})
    out = scoring.score_dataframe(stocks, pd.DataFrame(columns=["ts_code", "concept"]), lib)
    assert len(out) == 2
    assert out["score"].sum() == 0


def test_assign_layer_substring_match():
    """v0.1.3 子串匹配：复合概念名能命中关键词。"""
    # 「算力芯片」含「算力」→ 算力层
    assert chain.assign_layer({"算力芯片"}) == "算力"
    # 「AI大模型」含「大模型」→ 模型层
    assert chain.assign_layer({"AI大模型"}) == "模型"
    # 「多模态AI」含「多模态」→ 模型层
    assert chain.assign_layer({"多模态AI"}) == "模型"
    # 「汽车芯片」含「芯片」→ 算力层（新增通用关键词）
    assert chain.assign_layer({"汽车芯片"}) == "算力"
    # 「智能驾驶」精确匹配 → 应用层（不变）
    assert chain.assign_layer({"智能驾驶"}) == "应用"


def test_assign_layer_priority_unchanged():
    """v0.1.3 优先级保持：算力 > 模型 > 应用 > 数据 > 基础设施。"""
    # 同时含算力 + 应用关键词 → 算力
    assert chain.assign_layer({"算力芯片", "智能驾驶"}) == "算力"
    # 同时含模型 + 应用 → 模型
    assert chain.assign_layer({"AI大模型", "机器人"}) == "模型"


def test_cmd_score_filters_non_ai_stocks(lib):
    """compliance P1-1：在 CLI 评分前过滤无 AI 概念归属的股票。

    验证：通过模拟 cmd_score 中的过滤逻辑，混合股票列表后只输出有概念归属的。
    """
    stocks = pd.DataFrame({"ts_code": ["AI1.SH", "AI2.SH", "MAOTAI.SH", "NINEDAYS.SH"]})
    concepts = pd.DataFrame({
        "ts_code": ["AI1.SH", "AI1.SH", "AI2.SH"],
        "concept": ["人工智能", "GPU", "算力"],
    })
    # 模拟 cmd_score 中的过滤
    total_stocks = len(stocks)
    if not concepts.empty:
        stocks_with_concepts = stocks[stocks["ts_code"].isin(concepts["ts_code"].unique())]
    else:
        stocks_with_concepts = stocks.iloc[0:0]
    excluded = total_stocks - len(stocks_with_concepts)
    assert len(stocks_with_concepts) == 2
    assert excluded == 2
    assert set(stocks_with_concepts["ts_code"]) == {"AI1.SH", "AI2.SH"}
    # 实际评分时这两只股票会被纳入
    score_df = scoring.score_dataframe(stocks_with_concepts, concepts, lib)
    assert len(score_df) == 2
    assert set(score_df["ts_code"]) == {"AI1.SH", "AI2.SH"}