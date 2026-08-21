"""test_v02_multi — v0.2 多维评分 + 三子分 + 风险标签专项测试。

按 oracle v0.2 审核意见 + ADR-013/014/015/016/017 + 5 条合规防线：

覆盖：
1. 概念分级（ADR-013）：核心 vs 泛概念
2. 分位数阈值（ADR-014）：默认 quantile，亏损公司 loss_making 中性 50
3. 6 正向权重和 = 100%
4. 三子分渲染（ADR-016）
5. 风险标签独立扣分（ADR-010）+ N/A 不扣分
6. 缺失维度填中性 50（不重归一化）
7. 规则 manifest SHA256 锁定
8. 综合分不被报告渲染（合规防线 #4）
"""

import json

import pandas as pd
import pytest

from src.industry import rules, scoring


# ---------- Fixtures ----------

@pytest.fixture
def manifest():
    """加载真实规则（config/ 目录）。"""
    return rules.load_rules()


@pytest.fixture
def empty_ctx(manifest):
    """L1 用户上下文：财务/估值/成长表全空 + 无 AI 主营占比 + 空风险信号。"""
    return scoring.ScoringContext(
        manifest=manifest,
        financials=pd.DataFrame(columns=["ts_code", "roe", "gross_margin", "net_margin", "debt_to_assets", "ocfps"]),
        valuation=pd.DataFrame(columns=["ts_code", "pe_ttm", "pb", "peg", "total_mv"]),
        growth=pd.DataFrame(columns=["ts_code", "revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"]),
        ai_main_business=None,
        risk_signals={},
    )


@pytest.fixture
def fin_with_pool(manifest):
    """构造一个 5 行的财务池，用于测分位数。"""
    financials = pd.DataFrame({
        "ts_code": ["T1.SH", "T2.SH", "T3.SH", "T4.SH", "T5.SH"],
        "roe": [-5.0, 3.0, 8.0, 15.0, 25.0],
        "gross_margin": [10.0, 20.0, 30.0, 40.0, 50.0],
        "net_margin": [-5.0, 2.0, 8.0, 15.0, 25.0],
        "debt_to_assets": [80.0, 60.0, 40.0, 25.0, 10.0],
        "ocfps": [-1.0, 0.0, 0.5, 1.5, 3.0],
    })
    return scoring.ScoringContext(
        manifest=manifest,
        financials=financials,
        valuation=pd.DataFrame(columns=["ts_code", "pe_ttm", "pb", "peg", "total_mv"]),
        growth=pd.DataFrame(columns=["ts_code", "revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"]),
        ai_main_business=None,
        risk_signals={},
    )


@pytest.fixture
def val_with_pool(manifest):
    """构造估值池（含亏损公司）。"""
    valuation = pd.DataFrame({
        "ts_code": ["A.SH", "B.SH", "C.SH", "D.SH"],
        "pe_ttm": [-20.0, 15.0, 50.0, 200.0],  # A 亏损
        "pb": [1.0, 2.0, 5.0, 8.0],
        "peg": [None, 0.5, 2.0, 5.0],  # A PEG 缺失（亏损）
        "total_mv": [100.0, 80.0, 60.0, 40.0],
    })
    return scoring.ScoringContext(
        manifest=manifest,
        financials=pd.DataFrame(columns=["ts_code", "roe", "gross_margin", "net_margin", "debt_to_assets", "ocfps"]),
        valuation=valuation,
        growth=pd.DataFrame(columns=["ts_code", "revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"]),
        ai_main_business=None,
        risk_signals={},
    )


# ---------- 1. 概念分级（ADR-013） ----------

def test_concept_core_vs_peripheral(manifest):
    """核心概念命中 100，泛概念命中 40。"""
    # 核心
    score, detail = scoring._concept_score({"算力芯片"}, manifest)
    assert score == 100
    assert "算力芯片" in detail["concept_hits_core"]

    # 仅泛
    score, detail = scoring._concept_score({"智能驾驶"}, manifest)
    assert score == 40
    assert "智能驾驶" in detail["concept_hits_peripheral"]

    # 混合（核心胜出）
    score, detail = scoring._concept_score({"智能驾驶", "AI大模型"}, manifest)
    assert score == 100


def test_concept_no_match(manifest):
    """无核心/泛命中 → 0（理论上 cmd_score 已过滤）。"""
    score, detail = scoring._concept_score({"银行", "白酒"}, manifest)
    assert score == 0


def test_concept_white_list_loads(manifest):
    """白名单加载正确（8 个核心 + 3 个泛）。"""
    wl = rules.get_rules_data(manifest, "ai_concept_whitelist")
    assert len(wl["core"]) >= 7  # 至少 7 个核心
    assert len(wl["peripheral"]) >= 2
    assert wl["weights"]["core"] == 100
    assert wl["weights"]["peripheral"] == 40


# ---------- 2. 权重和 = 100% ----------

def test_six_weights_sum_to_100():
    """6 正向权重和必须 = 100%（oracle ADR-014 校验）。"""
    assert abs(sum(scoring.WEIGHTS.values()) - 1.0) < 1e-9


def test_sub_weights_sum_to_100():
    """子分权重和 = 100%（oracle ADR-016 校验）。"""
    assert abs(sum(scoring.SUB_WEIGHTS.values()) - 1.0) < 1e-9


# ---------- 3. 分位数阈值（ADR-014） ----------

def test_quantile_thresholds_default(manifest):
    """默认 mode = quantile。"""
    wl_fin = rules.get_rules_data(manifest, "financial_thresholds")
    wl_val = rules.get_rules_data(manifest, "valuation_thresholds")
    wl_growth = rules.get_rules_data(manifest, "growth_thresholds")
    assert wl_fin["mode"] == "quantile"
    assert wl_val["mode"] == "quantile"
    assert wl_growth["mode"] == "quantile"


def test_loss_making_neutral_50(val_with_pool):
    """亏损公司（PE<0）→ loss_making 子信号填中性 50（oracle P1-3 关键修复）。"""
    score, detail = scoring._valuation_score("A.SH", val_with_pool.valuation, {})
    pe_sub = detail["sub_scores"]["pe"]
    assert pe_sub["fallback"] == "loss_making_neutral"
    assert pe_sub["score"] == 50
    assert detail["loss_making"] is True


def test_quantile_normal_pool_valuation(val_with_pool):
    """正常公司 PE 落在池内分位数区间（不亏损）。"""
    score, detail = scoring._valuation_score("B.SH", val_with_pool.valuation, {})
    pe_sub = detail["sub_scores"]["pe"]
    assert pe_sub["fallback"] is None
    assert 0 <= pe_sub["score"] <= 100


# ---------- 4. 缺失维度 fallback ----------

def test_missing_dimension_neutral_50(empty_ctx):
    """缺失维度填中性 50（不重归一化权重）。"""
    result = scoring.score_stock_multi("T.SH", {"算力芯片"}, "算力", empty_ctx)
    # 概念 + 层级有数据，财务/估值/地位/成长都缺失
    # 财务维填 50，地位维填 50（无 total_mv），成长维填 50
    # 估值维填 50（无数据）
    detail = json.loads(result["detail"])
    assert detail["financial"]["quality_score"] == 50
    assert detail["valuation"]["valuation_score"] == 50
    assert detail["industry"]["position_score"] == 50
    assert detail["growth"]["growth_score"] == 50
    # detail.fallback.degraded_dimensions 应记录
    assert len(detail["fallback"]["degraded_dimensions"]) >= 1
    # integration_tier 至少为 L1
    assert detail["fallback"]["integration_tier"] in ("L1", "L3")


def test_financial_quantile_in_pool(fin_with_pool):
    """池内财务分位数：T5.SH（最高 ROE）应得 >= 80，T1.SH（最低/负）应得 <= 20。"""
    f_score_t5, f_detail_t5 = scoring._financial_score("T5.SH", fin_with_pool.financials, {})
    f_score_t1, f_detail_t1 = scoring._financial_score("T1.SH", fin_with_pool.financials, {})
    # T5.roe=25 是池内最大值 → 在 P80 区间（4/5 样本比它小）→ 80 分
    assert f_detail_t5["sub_scores"]["roe"]["score"] >= 80
    # T1.roe=-5 是池内最小值 → 在 P20 区间（4/5 样本比它大）→ 0 分
    assert f_detail_t1["sub_scores"]["roe"]["score"] <= 20


# ---------- 5. 三子分渲染（ADR-016） ----------

def test_three_subscores_present(fin_with_pool):
    """ai_score.detail 必须含三子分（oracle ADR-016）。"""
    result = scoring.score_stock_multi(
        "T5.SH", {"算力芯片"}, "算力", fin_with_pool
    )
    detail = json.loads(result["detail"])
    assert "ai_content_score" in detail["sub_scores"]
    assert "fundamental_score" in detail["sub_scores"]
    assert "risk_score" in detail["sub_scores"]
    # result 顶层也含三子分（DB 列）
    assert "ai_content_score" in result
    assert "fundamental_score" in result
    assert "risk_score" in result


def test_sub_scores_in_range(empty_ctx):
    """三子分必须都在 [0, 100]。"""
    result = scoring.score_stock_multi("T.SH", {"算力芯片"}, "算力", empty_ctx)
    assert 0 <= result["ai_content_score"] <= 100
    assert 0 <= result["fundamental_score"] <= 100
    assert 0 <= result["risk_score"] <= 100
    assert 0 <= result["score"] <= 100


# ---------- 6. 风险标签（ADR-010） ----------

def test_risk_label_st(manifest):
    """ST 名称 → -20。"""
    risk_rules = rules.get_rules_data(manifest, "risk_rules")
    score, detail = scoring._risk_score(
        "ST.SH",
        {"ST.SH": {"name": "ST 某某", "flags": {}}},
        risk_rules,
    )
    assert score == 80
    assert "st" in detail["risk_tags"]
    assert detail["risk_penalty"] == -20


def test_risk_label_na_no_penalty(manifest):
    """无权限标签（anns）→ N/A → 不扣分。"""
    risk_rules = rules.get_rules_data(manifest, "risk_rules")
    score, detail = scoring._risk_score(
        "X.SH",
        {"X.SH": {"name": "X", "flags": {}}},  # 无任何 anns 信号
        risk_rules,
    )
    # 3 个 L5 标签应列入 unassessed
    assert "audit_non_standard" in detail["unassessed_tags"]
    assert "major_shareholder_reduction" in detail["unassessed_tags"]
    assert "high_pledge" in detail["unassessed_tags"]
    assert detail["risk_penalty"] == 0


def test_risk_tags_aggregated(manifest):
    """多标签累加扣分。"""
    risk_rules = rules.get_rules_data(manifest, "risk_rules")
    score, detail = scoring._risk_score(
        "M.SH",
        {"M.SH": {"name": "ST 某某", "flags": {"suspension": True, "low_liquidity": True}}},
        risk_rules,
    )
    # st -20 + suspension -10 + low_liquidity -5 = -35 → score=65
    assert score == 65
    assert detail["risk_penalty"] == -35
    assert set(detail["risk_tags"]) == {"st", "suspension", "low_liquidity"}


# ---------- 7. 规则 manifest SHA256 ----------

def test_rules_manifest_locked():
    """同一目录加载的 manifest SHA256 必稳定。"""
    m1 = rules.load_rules()
    m2 = rules.load_rules()
    assert m1.sha256 == m2.sha256
    assert m1.version == m2.version
    # 必须含 6 个文件
    assert len(m1.files) == 6
    # 格式：v0.2-<sha12>
    assert m1.describe().startswith("v0.2-")
    assert len(m1.describe()) == len("v0.2-") + 12


def test_rules_manifest_in_detail(empty_ctx):
    """score.detail 必含 rules_manifest（逐文件 SHA12）。"""
    result = scoring.score_stock_multi("T.SH", {"算力芯片"}, "算力", empty_ctx)
    detail = json.loads(result["detail"])
    assert "rules_manifest" in detail
    assert len(detail["rules_manifest"]) == 6


# ---------- 8. 可复现性 ----------

def test_score_stock_multi_reproducible(fin_with_pool):
    """同输入跑两遍必同结果。"""
    r1 = scoring.score_stock_multi("T5.SH", {"算力芯片"}, "算力", fin_with_pool)
    r2 = scoring.score_stock_multi("T5.SH", {"算力芯片"}, "算力", fin_with_pool)
    assert r1["score"] == r2["score"]
    assert r1["ai_content_score"] == r2["ai_content_score"]
    assert r1["fundamental_score"] == r2["fundamental_score"]
    assert r1["risk_score"] == r2["risk_score"]


# ---------- 9. 综合分计算正确性 ----------

def test_final_score_includes_risk_penalty(manifest):
    """综合分 = ai_content * 0.40 + fundamental * 0.60 + risk_penalty。"""
    risk_rules = rules.get_rules_data(manifest, "risk_rules")
    ctx = scoring.ScoringContext(
        manifest=manifest,
        financials=pd.DataFrame(columns=["ts_code", "roe", "gross_margin", "net_margin", "debt_to_assets", "ocfps"]),
        valuation=pd.DataFrame(columns=["ts_code", "pe_ttm", "pb", "peg", "total_mv"]),
        growth=pd.DataFrame(columns=["ts_code", "revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"]),
        ai_main_business=None,
        risk_signals={"X.SH": {"name": "ST 某某", "flags": {}}},
    )
    result = scoring.score_stock_multi("X.SH", {"算力芯片"}, "算力", ctx)
    # ST -20 应把综合分压低
    assert result["score"] < 80  # 因为 ST 减 20 + 其他维度缺失填 50


def test_no_con_weight_dependency():
    """v0.2 不引用 con_weight（oracle ADR-015）。"""
    import inspect
    src = inspect.getsource(scoring)
    assert "con_weight" not in src, "v0.2 不应引用 con_weight（oracle ADR-015）"


# ---------- v0.2.1 — oracle 强制打回 #1/#2/#3 + 条件改进专项测试 ----------

def test_risk_unassessed_not_rendered_as_none(manifest):
    """oracle 强制打回 #1：空 flags 时 9 标签全未评估，unassessed 长度=9、triggered=0。

    这是 oracle 强制打回 #1 的核心修复：之前 dict.get(key, False) 静默判「未触发」，
    报告 650 行显示「（无）+ 风险子分 100」，是事实性错误陈述。
    """
    risk_rules = rules.get_rules_data(manifest, "risk_rules")
    score, detail = scoring._risk_score(
        "X.SH",
        {"X.SH": {"name": "正常公司", "flags": {}}},
        risk_rules,
    )
    # 9 个标签全部未评估（含 ST 因为 flags 不提供；ST 从股票名判定，name="正常公司"无 ST）
    # 实际：9 个标签里 8 个走 flags.get(None) → unassessed；st 从 name 判定 → triggered=[]
    assert detail["risk_penalty"] == 0
    assert len(detail["risk_tags"]) == 0
    assert len(detail["unassessed_tags"]) == 8  # 除 st 外全部未评估
    assert score == 100


def test_tier_reflects_degraded_count(empty_ctx):
    """oracle 强制打回 #2：tier 真实反映 degraded_dimensions 数量。

    修复前：len(degraded)==0 与 len(degraded)==4 都返回 L1，L3 分支不可达。
    修复后：0→L5 / 1→L4 / 2→L3 / 3→L2 / ≥4→L1
    """
    # 4 维全缺（empty_ctx）→ L1
    result = scoring.score_stock_multi("T.SH", {"算力芯片"}, "算力", empty_ctx)
    assert result["integration_tier"] == "L1"
    detail = json.loads(result["detail"])
    assert detail["fallback"]["integration_tier"] == "L1"
    assert detail["fallback"]["degraded_count"] == 4

    # 构造 ctx 仅缺 1 维（industry）—— 需 total_mv 充足才能取消 industry 降级
    from dataclasses import replace
    ctx_with_mv = replace(empty_ctx, valuation=_make_mv_pool_multi())
    result2 = scoring.score_stock_multi("T2.SH", {"算力芯片"}, "算力", ctx_with_mv)
    # 此时 valuation 不空（含 total_mv），但 financial/growth/industry.ai_main_business 都缺
    # 3 维 degraded → tier = L2
    assert result2["integration_tier"] == "L2", f"应得 L2，实际 {result2['integration_tier']}"
    detail2 = json.loads(result2["detail"])
    assert detail2["fallback"]["degraded_count"] == 3
    # degraded_dimensions 应包含 financial / growth / industry.ai_main_business（不含 valuation）
    assert "financial" in detail2["fallback"]["degraded_dimensions"]
    assert "growth" in detail2["fallback"]["degraded_dimensions"]
    assert "valuation" not in detail2["fallback"]["degraded_dimensions"]


def _make_mv_pool():
    """构造一个含 total_mv 的池，触发 industry 不降级。"""
    return pd.DataFrame({
        "ts_code": ["T.SH"],
        "pe_ttm": [None], "pb": [None], "peg": [None], "total_mv": [50.0],
    })


def _make_mv_pool_multi():
    """构造含 3 只股票 total_mv 的池（达到 industry 维调用的池大小要求）。"""
    return pd.DataFrame({
        "ts_code": ["T1.SH", "T2.SH", "T3.SH"],
        "pe_ttm": [None, None, None], "pb": [None, None, None], "peg": [None, None, None],
        "total_mv": [100.0, 50.0, 25.0],
    })


def test_fundamental_score_warning_marker():
    """oracle 强制打回 #2：fallback 子分渲染带 ⚠️ 标记。"""
    from src.report import generator
    import tempfile
    from pathlib import Path

    # 构造一个含 detail.fallback.degraded_dimensions 非空的行
    df = pd.DataFrame({
        "ts_code": ["T.SH"],
        "score": [60],
        "layer": ["算力"],
        "ai_content_score": [100.0],
        "fundamental_score": [50.0],
        "risk_score": [100],
        "integration_tier": ["L1"],
        "keyword_version": ["1.0.0 (x)"],
        "snapshot_date": ["20241201"],
        "scored_at": ["2024-12-01T00:00:00Z"],
        "detail": [json.dumps({
            "risk": {"risk_tags": [], "unassessed_tags": ["audit_non_standard"]},
            "fallback": {"degraded_dimensions": ["financial", "valuation", "growth", "industry.ai_main_business"], "integration_tier": "L1"},
        })],
    })

    with tempfile.TemporaryDirectory() as tmp:
        out = generator.generate_report(df, Path(tmp), "1.0.0 (x)")
        content = out.read_text(encoding="utf-8")
    # fundamental_score 应带 ⚠️
    assert "50.0 ⚠️" in content, f"应带 ⚠️ 标记：\n{content[:1500]}"
    # 报告应含「占位值」字样的运行态声明
    assert "占位值" in content


def test_data_sources_dynamic_generation():
    """oracle 强制打回 #3：DATA_SOURCES 动态生成，与 degraded_dimensions 对齐。"""
    from src.report import generator

    # L1 用户（4 维全缺）→ 应只显示 stock_basic + concept_cons
    src_l1 = generator._build_data_sources(
        ["financial", "valuation", "growth", "industry.ai_main_business"]
    )
    text_l1 = "\n".join(src_l1)
    assert "stock_basic" in text_l1
    assert "concept_cons" in text_l1
    assert "数据完整度" in text_l1
    assert "L1" in text_l1
    # L1 不应列 fina_indicator / daily_basic 等“未取数”以外的接口名称在 main 列表
    # （各 tier 都会列全部 9 个接口，但 mark 未取数）

    # L5（全数据齐全）→ 应含全部 9 个接口的“已取数”描述
    src_l5 = generator._build_data_sources([])
    text_l5 = "\n".join(src_l5)
    assert "L5" in text_l5
    assert "未取数" not in text_l5  # L5 全部已取数


def test_report_red_warning_in_body():
    """oracle 条件改进 P2-1：公司画像标题后有精简红色警示。"""
    from src.report import generator
    import tempfile
    from pathlib import Path

    df = pd.DataFrame({
        "ts_code": ["T.SH"],
        "score": [60], "layer": ["算力"],
        "ai_content_score": [85.0], "fundamental_score": [55.0], "risk_score": [90],
        "integration_tier": ["L5"],
        "keyword_version": ["1.0.0 (x)"], "snapshot_date": ["20241201"], "scored_at": ["2024-12-01T00:00:00Z"],
        "detail": [json.dumps({"risk": {"risk_tags": [], "unassessed_tags": []}, "fallback": {"degraded_dimensions": []}})],
    })
    with tempfile.TemporaryDirectory() as tmp:
        out = generator.generate_report(df, Path(tmp), "1.0.0 (x)")
        content = out.read_text(encoding="utf-8")

    # 精简红色警示在「公司画像」标题后出现
    portrait_idx = content.find("## 公司画像")
    assert portrait_idx > 0
    after_portrait = content[portrait_idx:portrait_idx+500]
    assert "红色警示（精简）" in after_portrait


def test_report_no_clean_word_in_body():
    """oracle 条件改进 P2-2 + 强制打回 #1 联动：脚注去除「清单」一词并修正事实冲突。"""
    from src.report import generator
    import tempfile
    from pathlib import Path

    df = pd.DataFrame({
        "ts_code": ["T.SH"],
        "score": [60], "layer": ["算力"],
        "ai_content_score": [85.0], "fundamental_score": [55.0], "risk_score": [90],
        "integration_tier": ["L5"],
        "keyword_version": ["1.0.0 (x)"], "snapshot_date": ["20241201"], "scored_at": ["2024-12-01T00:00:00Z"],
        "detail": [json.dumps({"risk": {"risk_tags": [], "unassessed_tags": []}, "fallback": {"degraded_dimensions": []}})],
    })
    with tempfile.TemporaryDirectory() as tmp:
        out = generator.generate_report(df, Path(tmp), "1.0.0 (x)")
        content = out.read_text(encoding="utf-8")

    # 「公司画像」后、免责声明前 区域不应出现裸「清单」一词
    portrait_idx = content.find("## 公司画像")
    disclaimer_idx = content.find("## 免责声明")
    body = content[portrait_idx:disclaimer_idx]
    assert "清单" not in body, f"合规防线 #2 要求去掉「清单」一词，实际内容:\n{body[:500]}"


def test_license_disclaimer_present():
    """oracle 条件改进 P2-3：持牌资质正面声明必须在 DISCLAIMERS 首位。"""
    from src.report import generator
    assert "未取得中国证监会核准的证券投资咨询业务资格" in generator.DISCLAIMERS[0]
    # 不应是第二句/后续句（首位）
    assert "自动化研究程序" in generator.DISCLAIMERS[0]


def test_distribution_restriction_present():
    """oracle 条件改进 P2-4：传播范围限制必须在 DISCLAIMERS 末尾。"""
    from src.report import generator
    assert "不得公开发布、转载、分发或用于任何商业用途" in generator.DISCLAIMERS[-1]


def test_unclassified_table_no_hardcoded_dash(manifest, empty_ctx):
    """oracle 条件改进 P2-5：未分类表的风险标签列复用主表解析逻辑，不硬编码「—」。"""
    from src.report import generator
    import tempfile
    from pathlib import Path

    # 构造未分类股票（layer=None）
    df = pd.DataFrame({
        "ts_code": ["UNCLASS.SH"],
        "score": [60], "layer": [None],
        "ai_content_score": [85.0], "fundamental_score": [55.0], "risk_score": [90],
        "integration_tier": ["L1"],
        "keyword_version": ["1.0.0 (x)"], "snapshot_date": ["20241201"], "scored_at": ["2024-12-01T00:00:00Z"],
        "detail": [json.dumps({"risk": {"risk_tags": [], "unassessed_tags": ["audit_non_standard"]}, "fallback": {"degraded_dimensions": ["financial"]}})],
    })
    with tempfile.TemporaryDirectory() as tmp:
        out = generator.generate_report(df, Path(tmp), "1.0.0 (x)")
        content = out.read_text(encoding="utf-8")
    # 未分类表应渲染「未评估」而非裸「—」
    assert "未评估" in content
    # 不应在未分类表行出现裸「 | — | 」或「 | — 」的标签列
    # 找到未分类表行
    import re
    unclass_lines = [ln for ln in content.split("\n") if "UNCLASS.SH" in ln]
    assert unclass_lines, "未分类行未生成"
    for ln in unclass_lines:
        # 标签列不应是裸「—」（应至少含「未评估」或 N/A 标签）
        parts = ln.split("|")
        tag_cell = parts[-2].strip() if len(parts) >= 2 else ""
        assert tag_cell != "—", f"未分类表风险标签不应硬编码为「—」：{ln}"