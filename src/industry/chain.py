"""产业链分层模块。

职责：
- 维护固定映射表（v0.1.3 子串匹配）
- 把每只股票分到五层：算力 / 模型 / 应用 / 数据 / 基础设施
- 提供 `assign_layer(ts_code, concepts)` 给评分引擎调用

按 oracle 必须修复 #3（评分维度正交性），层级归类走**固定映射表**，
与「概念归属」维度分离，避免同一信号重复计分。
v0.1.3 子串匹配：处理 Tushare 实际概念名（如「算力芯片」「AI大模型」）是复合词的情况。
v0.1.3 oracle ADR-007 正交性：LAYER_RULES 关键词与 keywords.yaml 的 ai_core_concepts 完全分离。
"""

from __future__ import annotations

import logging
from typing import Iterable

logger = logging.getLogger(__name__)

# 五层常量
LAYERS = ("算力", "模型", "应用", "数据", "基础设施")

# 固定映射：按概念关键词归类（先匹配到的层胜出）
# 优先级：算力 > 模型 > 应用 > 数据 > 基础设施
LAYER_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 算力层：AI 芯片、算力基础设施（v0.1.3 加通用「芯片」命中「算力芯片」「汽车芯片」）
    ("算力", ("GPU", "ASIC", "国产芯片", "算力", "光模块", "CPO", "FPGA", "AI芯片", "服务器", "芯片")),
    # 模型层：基础大模型、AI 平台
    ("模型", ("大模型", "大语言模型", "LLM", "AIGC", "ChatGPT", "多模态", "AGI", "深度学习", "神经网络")),
    # 数据层：训练数据、标注
    ("数据", ("数据标注", "语料", "训练数据", "数据要素")),
    # 应用层：AI 落地
    ("应用", ("机器人", "智能驾驶", "自动驾驶", "机器视觉", "智慧医疗", "金融科技", "智慧城市", "智慧交通", "AI+", "智能音箱", "智能客服")),
    # 基础设施：兜底
    ("基础设施", ("IDC", "数据中心", "液冷", "云计算", "边缘计算", "5G", "物联网", "数字孪生", "元宇宙")),
)


def assign_layer(concepts: Iterable[str]) -> str | None:
    """根据概念集合判定产业链层级（v0.1.3 子串匹配）。

    - 优先级：算力 > 模型 > 应用 > 数据 > 基础设施
    - 子串匹配：任一概念名包含关键词即命中（处理 Tushare「算力芯片」「AI大模型」等复合词）
    - 无命中返回 None
    """
    concept_set = {str(c).strip() for c in concepts if c}
    for layer, keywords in LAYER_RULES:
        for kw in keywords:
            if any(kw in c for c in concept_set):
                return layer
    return None


def assign_layers_for_dataframe(stocks_df, concepts_df) -> dict[str, str]:
    """批量归类：返回 {ts_code: layer}。"""
    # 聚合每只股票的概念集合
    grouped = concepts_df.groupby("ts_code")["concept"].apply(set).to_dict()
    result: dict[str, str] = {}
    for ts_code in stocks_df["ts_code"]:
        concepts = grouped.get(ts_code, set())
        result[ts_code] = assign_layer(concepts)
    return result