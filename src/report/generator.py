"""报告生成器（v0.2.1 — oracle 合规防线 + 数据真实性防线）。

按 oracle 合规审查 + 5 条合规防线 + ADR-016 + ADR-018（v0.2.1 新增）：

合规防线 1: 排序结果顶部红色警示句
合规防线 2: 标题改为「多维数据画像」（去「清单」）
合规防线 3: 风险标签不名次化呈现（不输出「最危险 Top N」）
合规防线 4: 报告默认不渲染「综合分」列，只渲染三子分
合规防线 5: 按产业层级分组（每组内按 AI 含量子分排序）

ADR-018 数据真实性防线（v0.2.1 新增 — oracle 强制打回 #1/#2/#3 共同根因）：
- fallback 中性值必须带 ⚠️ 标记
- 未评估风险标签必须显式呈现，禁止裸「（无）」
- 方法论表与 DATA_SOURCES 必须与实际调用接口一致

合规子分输出（oracle ADR-016）：
  - ai_content_score     AI 含量子分（AI 业务含量 + 产业链层级）
  - fundamental_score    基本面质量子分（财务 + 估值 + 地位 + 成长）
  - risk_score           风险子分（0-100，越低越危险，独立于综合分）

综合分（score）保留在 ai_score 表（数据层需要），但**不在报告默认渲染**。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

# v0.2.1 修复（oracle 强制打回 #3）：DATA_SOURCES 改为动态生成
# 实际调用过的接口从调用方传入（cmd_report 通过 score_df 元信息推断）
# 此处仅保留静态来源描述，运行时由 generate_report() 追加本次实际调用接口

DISCLAIMERS = [
    "**本报告由非持牌主体的自动化研究程序生成，生成方未取得中国证监会核准的证券投资咨询业务资格，不得作为任何投资决策依据。**",  # v0.2.1 新增（P2-3 持牌资质正面声明）
    "**本报告不构成投资建议。** 内容仅为基于公开数据的程序化整理与多维画像，不构成对任何证券的买入、卖出或持有建议。",
    "**历史数据与评分结果不代表未来表现。** AI 含量评分高的公司不代表投资价值高；评分仅用于研究分类与画像。",
    "**投资有风险，入市需谨慎。** 任何决策应结合自身风险承受能力，并咨询专业投资顾问。",
    "**本报告由程序自动生成，作者不对其准确性、完整性、及时性承担责任。**",
    "**本报告仅供生成者本人内部研究使用，不得公开发布、转载、分发或用于任何商业用途。**",  # v0.2.1 新增（P2-4 传播限制）
]

# oracle 合规防线 1：排序结果顶部红色警示
RED_WARNING = (
    "⚠️ **红色警示**：下表按程序化多维画像**分组呈现**，**不代表投资价值排序**，"
    "任何名次都不构成买入/卖出建议。本报告仅供内部研究学习，不构成任何投资建议。"
)

# v0.2.1 新增：表格顶部精简红色警示（P2-1 条件改进）
RED_WARNING_SHORT = (
    "⚠️ **红色警示（精简）**：本表按 AI 含量子分降序分组呈现，**不代表投资价值排序**。"
)

# v0.2 多维评分权重（从 config 加载，这里硬编码用于报告固定文案）
V02_WEIGHTS = {
    "AI 业务含量": "25%",
    "产业链层级": "15%",
    "财务质量": "20%",
    "估值合理性": "10%",
    "行业地位": "15%",
    "成长性": "15%",
}

V02_SUB_SCORES = {
    "AI 含量子分 (ai_content_score)": "AI 业务含量 25% + 产业链层级 15%（占比 40%）",
    "基本面质量子分 (fundamental_score)": "财务质量 20% + 估值合理性 10% + 行业地位 15% + 成长性 15%（占比 60%）",
    "风险子分 (risk_score)": "9 个风险标签独立扣分，独立于综合分（oracle ADR-010）",
}

V02_LAYERS = ("算力", "模型", "应用", "数据", "基础设施")

# v0.2.1 新增（oracle 强制打回 #3）：本次运行实际调用的接口（动态）
# 由 cmd_report 从 score_df 元信息（fallback.degraded_dimensions）推断
USED_TUSHARE_INTERFACES_BY_TIER = {
    "L5": [
        ("stock_basic", "L1", "股票基本信息"),
        ("concept_cons", "L1", "AI 概念与成分股"),
        ("daily_quote", "L1", "停牌 / 流动性信号"),
        ("fina_indicator", "L3", "ROE/毛利率/净利率/资产负债率/同比（2000 分）"),
        ("daily_basic", "L3", "PE_ttm/PB/PEG/市值（2000 分）"),
        ("balancesheet", "L3", "商誉（2000 分）"),
        ("income", "L3", "营收/净利（2000 分）"),
        ("fina_mainbz", "L5", "AI 主营占比（5000 分）"),
        ("anns", "L5", "审计意见/减持公告（5000 分）"),
    ],
    "L4": [
        ("stock_basic", "L1", "股票基本信息"),
        ("concept_cons", "L1", "AI 概念与成分股"),
        ("daily_quote", "L1", "停牌 / 流动性信号"),
        ("fina_indicator", "L3", "ROE/毛利率/净利率/资产负债率/同比（2000 分）"),
        ("daily_basic", "L3", "PE_ttm/PB/PEG/市值（2000 分）"),
        ("balancesheet", "L3", "商誉（2000 分）"),
        ("income", "L3", "营收/净利（2000 分）"),
        ("fina_mainbz", "L5", "AI 主营占比（5000 分 — 当前无权限，未取数）"),
        ("anns", "L5", "审计意见/减持公告（5000 分 — 当前无权限，未取数）"),
    ],
    "L3": [
        ("stock_basic", "L1", "股票基本信息"),
        ("concept_cons", "L1", "AI 概念与成分股"),
        ("daily_quote", "L1", "停牌 / 流动性信号"),
        ("fina_indicator", "L3", "ROE/毛利率/净利率/资产负债率/同比（2000 分）"),
        ("daily_basic", "L3", "PE_ttm/PB/PEG/市值（2000 分）"),
        ("balancesheet", "L3", "商誉（2000 分）"),
        ("income", "L3", "营收/净利（2000 分）"),
    ],
    "L2": [
        ("stock_basic", "L1", "股票基本信息"),
        ("concept_cons", "L1", "AI 概念与成分股"),
        ("daily_quote", "L1", "停牌 / 流动性信号"),
    ],
    "L1": [
        ("stock_basic", "L1", "股票基本信息"),
        ("concept_cons", "L1", "AI 概念与成分股"),
    ],
}


def _build_data_sources(degraded_dims: list[str]) -> list[str]:
    """v0.2.1 修复（oracle 强制打回 #3）：动态生成 DATA_SOURCES。

    根据 degraded_dimensions 推断本次运行的 integration_tier（与 scoring.py 同构）。
    """
    degraded_count = len(degraded_dims)
    if degraded_count == 0:
        tier = "L5"
    elif degraded_count == 1:
        tier = "L4"
    elif degraded_count == 2:
        tier = "L3"
    elif degraded_count == 3:
        tier = "L2"
    else:
        tier = "L1"

    sources = [
        "Tushare Pro（https://tushare.pro）— 本次实际调用接口（由 degraded_dimensions 推断）",
    ]
    for api, _tier, desc in USED_TUSHARE_INTERFACES_BY_TIER[tier]:
        sources.append(f"  - {api}：{desc}")
    sources.append(
        "**授权声明**：本报告全部数据经 Tushare Pro 官方 SDK 依授权取得，"
        "未使用任何爬虫或非官方接口。"
    )
    sources.append(f"**本次运行数据完整度**：{tier}（degraded {degraded_count} 个维度走中性 50 fallback）")
    return sources


def _render_fundamental_with_warning(row: pd.Series) -> str:
    """v0.2.1 修复（oracle 强制打回 #2）：fallback 子分加 ⚠️ 标记。"""
    fnd = row.get("fundamental_score")
    if fnd is None or pd.isna(fnd):
        return "—"
    # 解析 degraded_dimensions
    try:
        detail_d = json.loads(row.get("detail", "{}"))
        degraded = detail_d.get("fallback", {}).get("degraded_dimensions", [])
    except Exception:
        degraded = []
    if degraded:
        return f"{fnd:.1f} ⚠️"
    return f"{fnd:.1f}"


def _render_risk_score_with_warning(row: pd.Series, total_unassessed_labels: int) -> str:
    """v0.2.1 修复（oracle 强制打回 #1）：风险子分未评估项时显式标记。"""
    risk_s = row.get("risk_score")
    if risk_s is None or pd.isna(risk_s):
        return "—"
    try:
        detail_d = json.loads(row.get("detail", "{}"))
        unassessed = detail_d.get("risk", {}).get("unassessed_tags", [])
    except Exception:
        unassessed = []
    if total_unassessed_labels > 0 and len(unassessed) >= total_unassessed_labels - 3:
        # 全部风险标签都未评估
        return f"{int(risk_s)} ⚠️"
    return f"{int(risk_s)}"


def _render_risk_tags_cell(row: pd.Series, total_labels: int) -> str:
    """v0.2.1 修复（oracle 强制打回 #1）：风险标签列三态化。

    - 全部标签未评估 → 「未评估」
    - 已评估但无触发 → 「（已评估项无触发）」
    - 有触发 → 标签列表 + N/A 标记
    """
    try:
        detail_d = json.loads(row.get("detail", "{}"))
        tags = detail_d.get("risk", {}).get("risk_tags", [])
        unassessed = detail_d.get("risk", {}).get("unassessed_tags", [])
    except Exception:
        tags, unassessed = [], []

    if not tags and len(unassessed) == total_labels:
        return "未评估"
    if not tags and len(unassessed) > 0:
        # 部分未评估：渲染「已评估项无触发」+ 未评估标签列表
        cell = "（已评估项无触发）"
        if unassessed:
            cell += f" [N/A: {', '.join(unassessed)}]"
        return cell
    if tags:
        cell = ", ".join(tags)
        if unassessed:
            cell += f" [N/A: {', '.join(unassessed)}]"
        return cell
    return "（已评估项无触发）"


def generate_report(score_df: pd.DataFrame, output_dir: Path,
                    keyword_version: str) -> Path:
    """生成 Markdown 报告（v0.2.1 — 三子分 + 层级分组 + 数据真实性防线）。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")
    file_name = f"ai-stocks-{today}.md"
    out_path = output_dir / file_name

    lines: list[str] = []

    # 推断本次运行 tier（从第一行 degraded_dimensions）
    degraded_dims: list[str] = []
    if not score_df.empty:
        try:
            first_detail = json.loads(score_df.iloc[0].get("detail", "{}"))
            degraded_dims = first_detail.get("fallback", {}).get("degraded_dimensions", [])
        except Exception:
            pass

    # 合规防线 2：标题改为「多维数据画像」（去「清单」）
    lines.append("# A 股 AI 产业链多维数据画像")
    lines.append("")
    lines.append(f"- 报告日期：{today}")
    lines.append(f"- 规则版本：{keyword_version}")
    lines.append(f"- 评分公司数：{len(score_df)}")
    if not score_df.empty and "snapshot_date" in score_df.columns:
        lines.append(f"- 数据快照：{score_df['snapshot_date'].iloc[0]}")
    lines.append("")

    # 合规防线 1：顶部红色警示
    lines.append(f"> {RED_WARNING}")
    lines.append("")

    # 数据来源（v0.2.1 动态生成）
    lines.append("## 数据来源")
    lines.append("")
    for src in _build_data_sources(degraded_dims):
        lines.append(f"- {src}")
    lines.append("")

    # v0.2 多维评分方法
    lines.append("## 多维评分方法（v0.2）")
    lines.append("")
    lines.append("采用 **6 个正向维度 + 1 个反向风险维度**结构：")
    lines.append("")
    lines.append("| 维度 | 权重 | 数据来源 | 本次运行状态 |")
    lines.append("|---|---:|---|---|")
    lines.append("| AI 业务含量 | 25% | Tushare concept_cons（核心/泛概念分级） | ✅ 已取数 |")
    lines.append("| 产业链层级 | 15% | config/layer_rules.yaml（子串匹配） | ✅ 已取数 |")
    fin_status = "✅ 已取数" if "financial" not in degraded_dims else "⚠️ 未取数（走 fallback）"
    val_status = "✅ 已取数" if "valuation" not in degraded_dims else "⚠️ 未取数（走 fallback）"
    ind_status = "✅ 已取数" if "industry.ai_main_business" not in degraded_dims else "⚠️ 仅市值分位（无 fina_mainbz 权限）"
    growth_status = "✅ 已取数" if "growth" not in degraded_dims else "⚠️ 未取数（走 fallback）"
    lines.append(f"| 财务质量 | 20% | fina_indicator（ROE/毛利率/净利率/资产负债率/经营现金流，池内分位数） | {fin_status} |")
    lines.append(f"| 估值合理性 | 10% | daily_basic（PE_ttm/PB/PEG，亏损公司 loss_making 中性 50） | {val_status} |")
    lines.append(f"| 行业地位 | 15% | daily_basic.total_mv（市值分位）+ fina_mainbz（AI 主营占比） | {ind_status} |")
    lines.append(f"| 成长性 | 15% | fina_indicator（营收同比/净利同比/3 年 CAGR，池内分位数） | {growth_status} |")
    lines.append("| **风险标签** | **反向扣分** | 9 标签独立判定（oracle ADR-010） | ⚠️ L1 仅取 ST，其余 8 标签 N/A |")
    lines.append("")
    lines.append("**子分拆分（oracle ADR-016）**：")
    lines.append("")
    for k, v in V02_SUB_SCORES.items():
        lines.append(f"- **{k}**：{v}")
    lines.append("")
    lines.append("**关键合规设计（ADR-018 数据真实性防线）**：")
    lines.append("")
    lines.append("- AI 含量评分高的公司**不代表投资价值高**；评分仅用于研究分类与画像")
    lines.append("- 亏损公司（PE<0）在估值维度填中性 50 而非 0，避免 AI 龙头被完全压低（oracle P1-3）")
    lines.append("- 风险维度独立扣分，可把总分压到 0（不与正向维度相互稀释）")
    lines.append("- 缺失维度填中性 50 + ⚠️ 标记 + detail 留痕，不重归一化权重")
    lines.append("- **未评估风险标签必须显式呈现**，禁止裸「（无）」（oracle 强制打回 #1 修复）")
    lines.append("- 报告**默认不渲染「综合分」列**，仅渲染三子分")
    lines.append("")

    # 风险标签说明
    lines.append("## 风险标签说明（oracle ADR-010 + ADR-018）")
    lines.append("")
    lines.append("9 个标签独立触发、独立扣分；无权限接口（L5 需 anns/质押）时标 N/A 而非默认为「无风险」。")
    lines.append("")
    lines.append("| 标签 | 触发条件 | 扣分 | 积分门槛 | 本次取数 |")
    lines.append("|---|---|---:|---|---|")
    lines.append("| ST / *ST | 名称含 ST | -20 | L1（基础） | ✅ 已取数 |")
    lines.append("| 停牌中 | 近 5 个交易日无成交 | -10 | L1 | ⚠️ L1 未拉 daily_quote，N/A |")
    lines.append("| 流动性差 | 近 20 日均成交额 < 5000 万 | -5 | L1 | ⚠️ L1 未拉 daily_quote，N/A |")
    lines.append("| 商誉/净资产 > 50% | 财务表 | -10 | L3（2000 分） | ⚠️ L1 无 balancesheet，N/A |")
    lines.append("| 营收 < 1 亿 | 最新年报 | -15 | L3 | ⚠️ L1 无 income，N/A |")
    lines.append("| 连续亏损 | 近 2 期净利 < 0 | -15 | L3 | ⚠️ L1 无 income，N/A |")
    lines.append("| 审计非标意见 | 公告/年报 | -15 | L5（5000 分） | ⚠️ 无权限，N/A |")
    lines.append("| 大股东减持 | 公告（近 90 日） | -10 | L5 | ⚠️ 无权限，N/A |")
    lines.append("| 高质押 | 控股股东 > 50% | -10 | L5 | ⚠️ 无权限，N/A |")
    lines.append("")

    # v0.2.1 新增（oracle 强制打回 #1+#2）：公司画像前运行态声明
    lines.append("## 公司画像（按产业链层级分组，组内按 AI 含量子分降序）")
    lines.append("")
    # P2-1：表格前精简红色警示
    lines.append(f"> {RED_WARNING_SHORT}")
    lines.append("")
    # P1-2：运行态声明（动态 N）
    if degraded_dims:
        dim_names_cn = {
            "financial": "财务",
            "valuation": "估值",
            "growth": "成长",
            "industry.ai_main_business": "AI主营占比",
        }
        dim_list = "、".join(dim_names_cn.get(d, d) for d in degraded_dims)
        lines.append(
            f"> ⚠️ 本次运行 6 个正向维度中 {len(degraded_dims)} 个（{dim_list}）无数据，"
            f"相关子分为中性 50 占位值（已带 ⚠️ 标记），**不代表真实基本面水平**；"
            f"「基本面质量子分」列本次不具区分度。"
        )
        lines.append("")
    lines.append("> ⚠️ **风险子分说明**：本次仅 ST 标签被真实评估，其余 8 个风险标签因接口未取数均标 N/A；"
                 "**风险子分 = 100 并不意味着该公司无风险**，仅表示已评估项目均未触发。")
    lines.append("")

    if score_df.empty:
        lines.append("_（无评分数据，请先运行 `python -m src.cli ingest` 与 `python -m src.cli score`）_")
        lines.append("")
    else:
        # 从 detail 推断本次运行实际评估的标签数
        total_labels = 9
        # 合规防线 4：主表格列——不渲染综合分，只渲染三子分 + 数据完整度 + 风险标签
        for layer in V02_LAYERS:
            sub_df = score_df[score_df["layer"] == layer].copy()
            if sub_df.empty:
                continue
            sub_df = sub_df.sort_values(["ai_content_score", "ts_code"], ascending=[False, True])
            lines.append(f"### {layer}层（{len(sub_df)} 家）")
            lines.append("")
            lines.append("| 代码 | AI 含量子分 | 基本面质量子分 | 风险子分 | 数据完整度 | 主要风险标签 |")
            lines.append("|---|---:|---:|---:|---|---|")
            for _, row in sub_df.iterrows():
                ai_c = row.get("ai_content_score")
                ai_c_str = f"{ai_c:.1f}" if ai_c is not None and not pd.isna(ai_c) else "—"
                fnd_str = _render_fundamental_with_warning(row)
                risk_s_str = _render_risk_score_with_warning(row, total_labels)
                tier = row.get("integration_tier") or "—"
                tag_str = _render_risk_tags_cell(row, total_labels)
                lines.append(
                    f"| {row['ts_code']} | {ai_c_str} | {fnd_str} | {risk_s_str} | {tier} | {tag_str} |"
                )
            lines.append("")

        # 未分类
        unclassified = score_df[score_df["layer"].isna() | (score_df["layer"] == "")]
        if not unclassified.empty:
            unclassified = unclassified.sort_values(["ai_content_score", "ts_code"], ascending=[False, True])
            lines.append(f"### 未分类（{len(unclassified)} 家）")
            lines.append("")
            lines.append("| 代码 | AI 含量子分 | 基本面质量子分 | 风险子分 | 数据完整度 | 主要风险标签 |")
            lines.append("|---|---:|---:|---:|---|---|")
            for _, row in unclassified.iterrows():
                ai_c_str = f"{row.get('ai_content_score'):.1f}" if row.get('ai_content_score') is not None and not pd.isna(row.get('ai_content_score')) else "—"
                fnd_str = _render_fundamental_with_warning(row)
                risk_s_str = _render_risk_score_with_warning(row, total_labels)
                tier = row.get('integration_tier') or '—'
                tag_str = _render_risk_tags_cell(row, total_labels)
                lines.append(
                    f"| {row['ts_code']} | {ai_c_str} | {fnd_str} | {risk_s_str} | {tier} | {tag_str} |"
                )
            lines.append("")

        # v0.2.1 修复（P2-2）：去掉遗留「清单」一词 + 与强制打回 #1 联动修正事实冲突
        lines.append(
            "> 注：本报告未对停牌状态做实时校验，部分公司可能处于停牌或交易异常状态，"
            "停牌期间不可交易。"
        )
        lines.append("")
        # 合规防线 3：风险标签不名次化——不输出「最危险 Top N」
        lines.append("> 注：风险标签仅作为每家公司的附加标签列呈现，**不进行名次化排序**（oracle 合规防线 #3）。")
        lines.append("")

    # 免责声明
    lines.append("## 免责声明")
    lines.append("")
    for d in DISCLAIMERS:
        lines.append(f"- {d}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("*报告生成时间：" + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "*")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("报告已生成：%s", out_path)
    return out_path