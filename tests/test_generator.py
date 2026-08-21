"""test_generator — 报告生成器单测（v0.2）。

覆盖 oracle 合规要求：
- 标题用「多维数据画像」（v0.2 合规防线 #2：去「清单」/「推荐」）
- 含红色警示句（合规防线 #1）
- 默认不渲染综合分列（合规防线 #4）
- 按层级分组（合规防线 #5）
- 不名次化风险（合规防线 #3）
- 含数据来源清单 + 4 段免责声明
- 含三子分（oracle ADR-016）
"""

import json
from pathlib import Path

import pandas as pd

from src.report import generator


def _make_score_df(n=3, layer="算力"):
    """构造一个带三子分的评分 DataFrame。"""
    return pd.DataFrame({
        "ts_code": [f"A{i}.SH" for i in range(n)],
        "score": [60 + i for i in range(n)],
        "layer": [layer] * n,
        "ai_content_score": [85.0 + i for i in range(n)],
        "fundamental_score": [55.0 + i for i in range(n)],
        "risk_score": [90 - i * 5 for i in range(n)],
        "integration_tier": ["L3"] * n,
        "keyword_version": ["1.0.0 (x)"] * n,
        "snapshot_date": ["20241201"] * n,
        "scored_at": ["2024-12-01T00:00:00Z"] * n,
        "detail": [json.dumps({
            "risk": {"risk_tags": [], "unassessed_tags": []},
            "sub_scores": {"ai_content_score": 85.0, "fundamental_score": 55.0, "risk_score": 90},
        })] * n,
    })


def test_report_has_data_sources(tmp_path):
    """正文必须含数据来源清单。"""
    df = pd.DataFrame()
    out = generator.generate_report(df, tmp_path, "1.0.0 (abc123)")
    content = out.read_text(encoding="utf-8")
    assert "## 数据来源" in content
    assert "Tushare Pro" in content


def test_report_has_all_disclaimers(tmp_path):
    """必须含 4 段免责声明。"""
    df = pd.DataFrame()
    out = generator.generate_report(df, tmp_path, "1.0.0 (abc123)")
    content = out.read_text(encoding="utf-8")
    assert "不构成投资建议" in content
    assert "不代表未来表现" in content
    assert "投资有风险，入市需谨慎" in content
    assert "由程序自动生成" in content


def test_report_title_is_data_portrait_not_recommendation(tmp_path):
    """oracle v0.2 合规防线 #2：标题用「多维数据画像」而非「清单」/「推荐」。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (abc123)")
    content = out.read_text(encoding="utf-8")
    header = content.split("## ")[0]
    # 标题段含「多维数据画像」
    assert "多维数据画像" in header
    # 标题段不含「清单」「推荐」「Top」等荐股暗示词
    assert "推荐" not in header
    assert "Top" not in header
    # 「研究观察清单」v0.1 旧标题已弃用
    assert "研究观察清单" not in header


def test_report_has_red_warning(tmp_path):
    """oracle v0.2 合规防线 #1：顶部含红色警示句。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    assert "红色警示" in content
    assert "不代表投资价值排序" in content
    assert "不构成买入/卖出建议" in content


def test_report_layer_grouped(tmp_path):
    """oracle v0.2 合规防线 #5：按层级分组渲染。"""
    df = pd.concat([
        _make_score_df(n=2, layer="算力"),
        _make_score_df(n=1, layer="模型"),
        _make_score_df(n=3, layer="应用"),
    ], ignore_index=True)
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    # 含 3 个层级小节
    assert "### 算力层（2 家）" in content
    assert "### 模型层（1 家）" in content
    assert "### 应用层（3 家）" in content


def test_report_no_comprehensive_score_column(tmp_path):
    """oracle v0.2 合规防线 #4：主表格列不渲染综合分 score。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    # 找到「## 公司画像」段
    portrait_idx = content.find("## 公司画像")
    assert portrait_idx > 0
    after = content[portrait_idx:]
    disclaimer_idx = after.find("## 免责声明")
    portrait_section = after if disclaimer_idx < 0 else after[:disclaimer_idx]
    # 表格表头：以 | 开头且含 "AI 含量子分" 的行
    header_line = next(
        (ln for ln in portrait_section.split("\n")
         if ln.startswith("|") and "AI 含量子分" in ln),
        None,
    )
    assert header_line is not None, f"未找到表格表头，section:\n{portrait_section[:500]}"
    assert "基本面质量子分" in header_line, f"表头缺基本面质量子分: {header_line}"
    assert "风险子分" in header_line, f"表头缺风险子分: {header_line}"
    assert "综合分" not in header_line, f"表头不应含综合分: {header_line}"


def test_report_no_risk_top_n(tmp_path):
    """oracle v0.2 合规防线 #3：风险标签不名次化，不输出「最危险 Top N」。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    # 不含「最危险」「风险排名」「Risk Top」等
    assert "最危险" not in content
    assert "风险排名" not in content
    assert "Risk Top" not in content
    # 但应有「不进行名次化排序」注释
    assert "不进行名次化排序" in content


def test_report_empty_score_handled(tmp_path):
    """空评分数据不报错，提示用户先跑 ingest。"""
    df = pd.DataFrame()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    assert "ingest" in content


def test_report_includes_keyword_version(tmp_path):
    """报告头部应含 keyword_version。"""
    df = pd.DataFrame()
    out = generator.generate_report(df, tmp_path, "1.0.0 (abc123)")
    content = out.read_text(encoding="utf-8")
    assert "1.0.0 (abc123)" in content


def test_report_filename_has_date(tmp_path):
    """文件名带日期 ai-stocks-<date>.md。"""
    df = pd.DataFrame()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    assert out.name.startswith("ai-stocks-")
    assert out.name.endswith(".md")


def test_report_has_suspension_warning(tmp_path):
    """compliance P1-2：报告公司画像末尾必须含停牌提示脚注（v0.2.1 去除「清单」一词）。"""
    df = _make_score_df(n=1, layer="算力")
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    # 脚注「本报告未对停牌状态做实时校验...停牌期间不可交易」必须在公司画像表格之后、免责声明之前
    table_pos = content.find("| A0.SH |")
    foot_pos = content.find("本报告未对停牌状态做实时校验")
    disclaimer_pos = content.find("## 免责声明")
    assert table_pos > 0
    assert foot_pos > 0
    assert foot_pos > table_pos
    assert foot_pos < disclaimer_pos
    # v0.2.1 合规防线 #2：脚注不应再含「清单」一词
    foot_block = content[foot_pos:disclaimer_pos]
    assert "清单" not in foot_block, "合规防线 #2 要求去掉「清单」一词"


def test_report_multi_dimensional_method_section(tmp_path):
    """v0.2 报告必须含「多维评分方法」章节。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    assert "## 多维评分方法" in content
    # 6 个正向维度 + 1 风险
    assert "AI 业务含量" in content
    assert "产业链层级" in content
    assert "财务质量" in content
    assert "估值合理性" in content
    assert "行业地位" in content
    assert "成长性" in content
    assert "风险标签" in content


def test_report_risk_label_explanation(tmp_path):
    """v0.2 报告必须含「风险标签说明」章节。"""
    df = _make_score_df()
    out = generator.generate_report(df, tmp_path, "1.0.0 (x)")
    content = out.read_text(encoding="utf-8")
    assert "## 风险标签说明" in content
    assert "ST" in content
    assert "停牌" in content
    assert "商誉" in content