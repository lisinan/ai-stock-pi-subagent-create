"""AI 产业链多维评分引擎（v0.2）。

按 oracle ADR-013/014/015/016/017 + 5 条合规防线：

维度（6 正向 + 1 反向风险，权重和 = 100%）：
  - concept   25%  AI 业务含量（核心/泛分级，oracle ADR-013）
  - layer     15%  产业链层级（config/layer_rules.yaml 子串匹配）
  - financial 20%  财务质量（5 子信号，池内分位数 oracle ADR-014）
  - valuation 10%  估值合理性（PE/PB/PEG，亏损公司 loss_making 中性 50）
  - industry  15%  行业地位（市值分位 + AI 主营占比，L1 时仅市值）
  - growth    15%  成长性（营收同比/净利同比/CAGR，池内分位数）
  - risk       反向 风险标签扣分（独立于 100%，9 标签 ADR-010）

输出三个子分（oracle ADR-016 合规防线 #4）：
  - ai_content_score    = (0.25*concept + 0.15*layer) / 0.40  → AI 含量子分
  - fundamental_score   = (0.20*financial + 0.10*valuation + 0.15*industry + 0.15*growth) / 0.60
  - risk_score          = clamp(100 + risk_penalty, 0, 100)

final_score（综合分）= ai_content 0.40 + fundamental 0.60 + risk_penalty
**报告默认不渲染综合分列**，仅渲染三子分 + 层级分组（合规防线 #1/#5）。

缺失维度 fallback：填中性 50 + detail.fallback 标记，不重归一化权重（oracle ADR-014）。
亏损公司（pe_ttm<0）：loss_making 子信号填中性 50，避免 AI 龙头被完全压低。

可复现性：同输入（同快照 + 同规则版本）必出同输出（oracle ADR-006 + ADR-017）。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from . import chain as chain_mod
from .rules import RulesManifest, get_rules_data, load_rules

logger = logging.getLogger(__name__)

# ---------- 权重常量 ----------
WEIGHTS: dict[str, float] = {
    "concept": 0.25,
    "layer": 0.15,
    "financial": 0.20,
    "valuation": 0.10,
    "industry": 0.15,
    "growth": 0.15,
}
# 校验：6 正向权重和 = 100%
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "权重和必须 = 100%"

# 子分权重（合规拆分）
SUB_WEIGHTS: dict[str, float] = {
    "ai_content": 0.40,       # concept 25% + layer 15%
    "fundamental": 0.60,      # financial 20% + valuation 10% + industry 15% + growth 15%
}

# 缺失维度 fallback 中性分
NEUTRAL_FALLBACK = 50

# 关键词库路径（兼容 v0.1 测试）
KEYWORDS_FILE = Path(__file__).parent / "keywords.yaml"


# ---------- 词库加载（兼容 v0.1） ----------

@dataclass(frozen=True)
class KeywordLibrary:
    """词库（兼容 v0.1）。"""

    version: str
    core: frozenset[str]
    peripheral: frozenset[str]
    sha256: str

    def describe(self) -> str:
        return f"{self.version} ({self.sha256[:12]})"


def load_keywords(path: Path = KEYWORDS_FILE) -> KeywordLibrary:
    """加载并锁定词库。"""
    if not path.exists():
        raise FileNotFoundError(f"关键词库不存在：{path}")
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    version = str(data.get("version", "0.0.0"))
    core = frozenset(str(x) for x in data.get("ai_core_concepts", []))
    peripheral = frozenset(str(x) for x in data.get("ai_peripheral_concepts", []))
    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return KeywordLibrary(version=version, core=core, peripheral=peripheral, sha256=sha)


# ---------- 维度子信号定义 ----------

@dataclass(frozen=True)
class ScoringContext:
    """评分上下文（一次评分所需的全部数据）。"""

    manifest: RulesManifest
    financials: pd.DataFrame       # ts_code, roe, gross_margin, net_margin, debt_to_assets, ocfps
    valuation: pd.DataFrame         # ts_code, pe_ttm, pb, total_mv
    growth: pd.DataFrame            # ts_code, revenue_yoy, netprofit_yoy, revenue_cagr_3y
    ai_main_business: dict[str, float] | None = None  # ts_code -> AI ratio（5000 分接口，无则 None）
    risk_signals: dict[str, dict[str, Any]] = field(default_factory=dict)
    # risk_signals[ts_code] = {"flags": {...}, "name": "xxx"}


# ---------- Concept 维（ADR-013） ----------

def _concept_score(concepts: set[str], manifest: RulesManifest) -> tuple[float, dict]:
    """AI 业务含量维度（oracle ADR-013）：核心 vs 泛概念分级。

    - 命中核心概念任一 → 100
    - 仅命中泛概念 → 40
    - 都未命中 → 0（理论上 cmd_score 已过滤，这种情况不该出现）
    """
    wl = get_rules_data(manifest, "ai_concept_whitelist")
    core = {str(x).strip() for x in wl.get("core", [])}
    peripheral = {str(x).strip() for x in wl.get("peripheral", [])}
    weights = wl.get("weights", {"core": 100, "peripheral": 40})

    if not concepts:
        return 0.0, {"concept_hits_core": [], "concept_hits_peripheral": [], "concept_score": 0.0}

    concepts_clean = {str(c).strip() for c in concepts if c}
    core_hits = sorted(concepts_clean & core)
    peripheral_hits = sorted(concepts_clean & peripheral)

    if core_hits:
        score = float(weights.get("core", 100))
    elif peripheral_hits:
        score = float(weights.get("peripheral", 40))
    else:
        score = 0.0

    return score, {
        "concept_hits_core": core_hits,
        "concept_hits_peripheral": peripheral_hits,
        "concept_score": score,
    }


# ---------- Layer 维 ----------

def _layer_score(layer: str | None, layer_rules: dict) -> tuple[float, dict]:
    """产业链层级维度（从 config/layer_rules.yaml 读取 base_score）。"""
    if layer is None:
        return 0.0, {"assigned_layer": None, "layer_score": 0.0}
    for rule in layer_rules.get("rules", []):
        if rule.get("layer") == layer:
            return float(rule.get("base_score", 0)), {
                "assigned_layer": layer,
                "layer_score": float(rule.get("base_score", 0)),
            }
    return 0.0, {"assigned_layer": layer, "layer_score": 0.0}


# ---------- 分位数工具 ----------

def _quantile_score(value: float, pool: pd.Series, reversed: bool = False) -> float | None:
    """对单个信号按池内百分位映射 0-100。

    reversed=False（正向，如 ROE/毛利率/增速）：value 越大得分越高。
        p = (pool < value).mean()   # 比 value 小的样本比例
        p >= 0.9 → 100（P90 高分）
        p <= 0.1 → 0   （P10 低分）

    reversed=True（反向，如 PE/PB/PEG）：value 越小得分越高。
        p = (pool > value).mean()   # 比 value 大的样本比例
        p >= 0.9 → 100（P90 低值高分）
        p <= 0.1 → 0   （P10 高值低分）

    返回 None 表示池为空（无法计算分位数）。
    """
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    pool_clean = pool.dropna()
    if len(pool_clean) < 3:
        # 池太小，分位数无意义 → 中性 50
        return NEUTRAL_FALLBACK

    if reversed:
        # 反向：value 越小越好
        p = (pool_clean > value).mean()  # 多少样本比 value 大
        if p >= 0.9:
            return 100  # 90% 的样本比我大 → 我是 P10 → 高分
        if p >= 0.75:
            return 80
        if p >= 0.5:
            return 60
        if p >= 0.25:
            return 40
        return 20  # 我是 P90（高于 90% 样本）→ 低分
    else:
        # 正向：value 越大越好
        p = (pool_clean < value).mean()  # 多少样本比 value 小
        if p >= 0.9:
            return 100  # 90% 的样本比我小 → 我是 P90 → 高分
        if p >= 0.75:
            return 80
        if p >= 0.5:
            return 60
        if p >= 0.25:
            return 40
        return 0  # 我是 P10（低于 90% 样本）→ 低分


def _absolute_score(value: float, threshold_map: dict, reversed: bool = False) -> float:
    """绝对值阈值映射（fallback 用）。"""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return NEUTRAL_FALLBACK
    # 简化：直接按阈值表评估（这里只实现正反向标志，实际由调用方传具体阈值）
    return NEUTRAL_FALLBACK


# ---------- Financial 维 ----------

def _financial_score(
    ts_code: str, financials: pd.DataFrame, fin_thresholds: dict
) -> tuple[float, dict]:
    """财务质量维度（5 子信号）。"""
    sig_cols = ["roe", "grossprofit_margin", "netprofit_margin", "debt_to_assets", "ocfps"]
    sig_alias = {"roe": "roe", "grossprofit_margin": "grossprofit_margin",
                  "netprofit_margin": "netprofit_margin", "debt_to_assets": "debt_to_assets",
                  "ocfps": "ocfps"}

    # v0.3 bug 修复：空 DataFrame 没有 ts_code 列，先判断
    if financials.empty or "ts_code" not in financials.columns:
        return NEUTRAL_FALLBACK, {
            "quality_score": NEUTRAL_FALLBACK,
            "sub_scores": {s: {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"} for s in sig_cols},
        }
    row = financials[financials["ts_code"] == ts_code]
    if row.empty:
        # 全维度缺失 → 中性 50
        return NEUTRAL_FALLBACK, {
            "quality_score": NEUTRAL_FALLBACK,
            "sub_scores": {s: {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"} for s in sig_cols},
        }

    row = row.iloc[0]
    sub_scores: dict[str, dict] = {}
    for col in sig_cols:
        val = row.get(col)
        if val is None or (isinstance(val, float) and np.isnan(val)):
            sub_scores[col] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "missing_signal"}
        else:
            pool = financials[col].dropna()
            reversed_flag = (col == "debt_to_assets")  # 负债率反向
            score = _quantile_score(float(val), pool, reversed=reversed_flag)
            if score is None:
                sub_scores[col] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "empty_pool"}
            else:
                sub_scores[col] = {"score": float(score), "value": float(val), "fallback": None}

    # 等权平均
    sub_values = [s["score"] for s in sub_scores.values()]
    quality_score = float(np.mean(sub_values))

    return quality_score, {
        "quality_score": round(quality_score, 2),
        "sub_scores": sub_scores,
        "raw_roe": row.get("roe"),
        "raw_gross_margin": row.get("grossprofit_margin"),
        "raw_net_margin": row.get("netprofit_margin"),
        "raw_debt_to_assets": row.get("debt_to_assets"),
        "raw_ocfps": row.get("ocfps"),
    }


# ---------- Valuation 维 ----------

def _valuation_score(
    ts_code: str, valuation: pd.DataFrame, val_thresholds: dict
) -> tuple[float, dict]:
    """估值合理性维度（PE/PB/PEG）。

    亏损公司（PE<0）→ loss_making 标记 + 该子信号填中性 50（oracle P1-3）。
    """
    # v0.3 bug 修复：空 DataFrame 没有 ts_code 列，先判断
    if valuation.empty or "ts_code" not in valuation.columns:
        return NEUTRAL_FALLBACK, {
            "valuation_score": NEUTRAL_FALLBACK,
            "pe": None, "pb": None, "peg": None,
            "sub_scores": {"pe": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "pb": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "peg": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"}},
            "loss_making": None,
        }
    row = valuation[valuation["ts_code"] == ts_code]
    if row.empty:
        return NEUTRAL_FALLBACK, {
            "valuation_score": NEUTRAL_FALLBACK,
            "pe": None, "pb": None, "peg": None,
            "sub_scores": {"pe": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "pb": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "peg": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"}},
            "loss_making": None,
        }

    row = row.iloc[0]
    pe = row.get("pe_ttm")
    pb = row.get("pb")
    peg = row.get("peg")

    sub_scores: dict[str, dict] = {}

    # PE
    if pe is None or (isinstance(pe, float) and np.isnan(pe)):
        sub_scores["pe"] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "missing_signal"}
        loss_making = None
    elif pe < 0:
        sub_scores["pe"] = {"score": NEUTRAL_FALLBACK, "value": float(pe),
                            "fallback": "loss_making_neutral"}
        loss_making = True
    else:
        pool = valuation["pe_ttm"].dropna()
        pool = pool[pool >= 0]  # 排除亏损
        score = _quantile_score(float(pe), pool, reversed=True)
        if score is None:
            sub_scores["pe"] = {"score": NEUTRAL_FALLBACK, "value": float(pe), "fallback": "empty_pool"}
        else:
            sub_scores["pe"] = {"score": float(score), "value": float(pe), "fallback": None}
        loss_making = False

    # PB
    if pb is None or (isinstance(pb, float) and np.isnan(pb)):
        sub_scores["pb"] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "missing_signal"}
    elif pb < 0:
        sub_scores["pb"] = {"score": 0, "value": float(pb), "fallback": "negative_pb"}
    else:
        pool = valuation["pb"].dropna()
        score = _quantile_score(float(pb), pool, reversed=True)
        if score is None:
            sub_scores["pb"] = {"score": NEUTRAL_FALLBACK, "value": float(pb), "fallback": "empty_pool"}
        else:
            sub_scores["pb"] = {"score": float(score), "value": float(pb), "fallback": None}

    # PEG（缺失时按 fallback 权重：PE 50% + PB 50%）
    if peg is None or (isinstance(peg, float) and np.isnan(peg)):
        sub_scores["peg"] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "missing_peg"}
        # 合成时给 PE/PB 各 50% 权重
        pe_w, pb_w = 0.5, 0.5
    else:
        pool = valuation["peg"].dropna()
        score = _quantile_score(float(peg), pool, reversed=True)
        if score is None:
            sub_scores["peg"] = {"score": NEUTRAL_FALLBACK, "value": float(peg), "fallback": "empty_pool"}
        else:
            sub_scores["peg"] = {"score": float(score), "value": float(peg), "fallback": None}
        pe_w, pb_w = 1/3, 1/3

    # 合成
    val_score = pe_w * sub_scores["pe"]["score"] + pb_w * sub_scores["pb"]["score"] + (1 - pe_w - pb_w) * sub_scores["peg"]["score"]

    return val_score, {
        "valuation_score": round(val_score, 2),
        "pe": pe, "pb": pb, "peg": peg,
        "sub_scores": sub_scores,
        "loss_making": loss_making,
    }


# ---------- Industry 维 ----------

def _industry_score(
    ts_code: str, valuation: pd.DataFrame, ai_main_business: dict[str, float] | None
) -> tuple[float, dict]:
    """行业地位维度：市值分位 (60%) + AI 主营占比 (40%)。

    无 fina_mainbz 权限时 → 市值分位占 100%。
    """
    # v0.3 bug 修复：空 DataFrame 没有 ts_code 列，先判断
    if valuation.empty or "ts_code" not in valuation.columns or "total_mv" not in valuation.columns:
        return NEUTRAL_FALLBACK, {
            "position_score": NEUTRAL_FALLBACK,
            "market_cap_rank": None,
            "main_business_ai_ratio": None,
            "fallback": "no_market_cap",
        }
    row = valuation[valuation["ts_code"] == ts_code]
    if row.empty:
        return NEUTRAL_FALLBACK, {
            "position_score": NEUTRAL_FALLBACK,
            "market_cap_rank": None,
            "main_business_ai_ratio": None,
            "fallback": "no_market_cap",
        }

    total_mv = row["total_mv"].iloc[0]
    pool = valuation["total_mv"].dropna()

    # 市值分位（池内降序排名）
    rank = (pool > total_mv).sum() + 1  # 降序排名
    rank_pct = rank / len(pool) if len(pool) > 0 else 0.5

    # 市值分位映射：前 10%→100, 10-25%→80, 25-50%→60, 50-75%→40, 后 25%→20
    if rank_pct <= 0.1:
        mv_score = 100
    elif rank_pct <= 0.25:
        mv_score = 80
    elif rank_pct <= 0.5:
        mv_score = 60
    elif rank_pct <= 0.75:
        mv_score = 40
    else:
        mv_score = 20

    # AI 主营占比（无权限时按 fallback 100% 市值权重）
    if ai_main_business is not None:
        ratio = ai_main_business.get(ts_code, None)
        if ratio is not None and ratio > 0:
            ai_score = ratio * 100
            position_score = 0.6 * mv_score + 0.4 * ai_score
        else:
            # fina_mainbz 有拉，但该公司为空 → 退化为仅市值
            ai_score = None
            position_score = mv_score
    else:
        ai_score = None
        position_score = mv_score  # fallback：仅市值

    return position_score, {
        "position_score": round(position_score, 2),
        "market_cap_rank": int(rank),
        "main_business_ai_ratio": ai_score,
        "market_cap_score": mv_score,
        "fallback": "mv_only" if ai_score is None else None,
    }


# ---------- Growth 维 ----------

def _growth_score(
    ts_code: str, growth: pd.DataFrame, growth_thresholds: dict
) -> tuple[float, dict]:
    """成长性维度（3 子信号加权合成）。"""
    # v0.3 bug 修复：空 DataFrame 没有 ts_code 列，先判断
    if growth.empty or "ts_code" not in growth.columns:
        return NEUTRAL_FALLBACK, {
            "growth_score": NEUTRAL_FALLBACK,
            "sub_scores": {"revenue_yoy": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "netprofit_yoy": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "revenue_cagr_3y": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"}},
        }
    row = growth[growth["ts_code"] == ts_code]
    if row.empty:
        return NEUTRAL_FALLBACK, {
            "growth_score": NEUTRAL_FALLBACK,
            "sub_scores": {"revenue_yoy": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "netprofit_yoy": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"},
                           "revenue_cagr_3y": {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "no_data"}},
        }

    row = row.iloc[0]
    sub_scores: dict[str, dict] = {}
    for col in ("revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"):
        val = row.get(col)
        if val is None or (isinstance(val, float) and np.isnan(val)):
            sub_scores[col] = {"score": NEUTRAL_FALLBACK, "value": None, "fallback": "missing_signal"}
        else:
            pool = growth[col].dropna()
            score = _quantile_score(float(val), pool, reversed=False)
            if score is None:
                sub_scores[col] = {"score": NEUTRAL_FALLBACK, "value": float(val), "fallback": "empty_pool"}
            else:
                sub_scores[col] = {"score": float(score), "value": float(val), "fallback": None}

    weights = {"revenue_yoy": 0.4, "netprofit_yoy": 0.3, "revenue_cagr_3y": 0.3}
    growth_score = sum(weights[k] * sub_scores[k]["score"] for k in weights)

    return growth_score, {
        "growth_score": round(growth_score, 2),
        "sub_scores": sub_scores,
    }


# ---------- Risk 维（9 标签） ----------

def _risk_score(
    ts_code: str, risk_signals: dict[str, dict], risk_rules: dict
) -> tuple[float, dict]:
    """风险标签维度（独立扣分）。

    返回 (risk_score, detail)：
    - risk_score = clamp(100 + sum(points), 0, 100)
    - 命中的标签名列表、未评估的标签列表（无权限时）
    """
    info = risk_signals.get(ts_code, {"flags": {}, "name": ""})
    flags = info.get("flags", {})
    stock_name = info.get("name", "")

    rules = risk_rules.get("risk_labels", [])
    triggered: list[dict] = []  # [{id, description, points}]
    unassessed: list[str] = []  # 因权限未评估的标签
    penalty = 0

    for rule in rules:
        label_id = rule["id"]
        tier = rule.get("integration_tier", "L1")
        points = rule.get("points", 0)
        na_fallback = rule.get("na_fallback", False)

        # 各标签触发判定（v0.2.1 — oracle 强制打回 #1：三态化）
        # 语义：None=未评估（不算触发也不扣分），True=触发，False=未触发
        is_triggered = False
        if label_id == "st":
            # ST 是 L1 基础信号，可从股票名直接判定，不需要 flag
            is_triggered = "ST" in (stock_name or "")
        else:
            # 其余标签走三态判定
            val = flags.get(label_id, None)
            if val is None:
                # 未评估（L1 默认无 daily_quote/balancesheet/income 信号时即为 None）
                unassessed.append(label_id)
            else:
                is_triggered = bool(val)

        if is_triggered:
            triggered.append({"id": label_id, "description": rule.get("description", ""), "points": points})
            penalty += points

    risk_score = max(0, min(100, 100 + penalty))

    return risk_score, {
        "risk_score": risk_score,
        "risk_tags": [t["id"] for t in triggered],
        "risk_penalty": penalty,
        "triggered_details": triggered,
        "unassessed_tags": unassessed,
    }


# ---------- 7 维评分总入口 ----------

def score_stock_multi(
    ts_code: str,
    concepts: set[str],
    layer: str | None,
    ctx: ScoringContext,
) -> dict:
    """7 维评分主入口。

    返回：
    - ts_code, score（综合分，0-100）
    - layer
    - ai_content_score (子分 1)
    - fundamental_score (子分 2)
    - risk_score (子分 3)
    - detail (JSON 字符串：6 维 + 风险 + 规则 manifest + 数据完整度)
    """
    fin_thresholds = get_rules_data(ctx.manifest, "financial_thresholds")
    val_thresholds = get_rules_data(ctx.manifest, "valuation_thresholds")
    growth_thresholds = get_rules_data(ctx.manifest, "growth_thresholds")
    layer_rules = get_rules_data(ctx.manifest, "layer_rules")
    risk_rules = get_rules_data(ctx.manifest, "risk_rules")
    wl = get_rules_data(ctx.manifest, "ai_concept_whitelist")

    # 1. concept 维
    c_score, c_detail = _concept_score(concepts, ctx.manifest)

    # 2. layer 维
    l_score, l_detail = _layer_score(layer, layer_rules)

    # 3. financial 维
    f_score, f_detail = _financial_score(ts_code, ctx.financials, fin_thresholds)

    # 4. valuation 维
    v_score, v_detail = _valuation_score(ts_code, ctx.valuation, val_thresholds)

    # 5. industry 维
    i_score, i_detail = _industry_score(ts_code, ctx.valuation, ctx.ai_main_business)

    # 6. growth 维
    g_score, g_detail = _growth_score(ts_code, ctx.growth, growth_thresholds)

    # 7. risk 维
    r_score, r_detail = _risk_score(ts_code, ctx.risk_signals, risk_rules)

    # 子分合成（oracle ADR-016）
    ai_content_score = (WEIGHTS["concept"] * c_score + WEIGHTS["layer"] * l_score) / SUB_WEIGHTS["ai_content"]
    fundamental_score = (
        WEIGHTS["financial"] * f_score
        + WEIGHTS["valuation"] * v_score
        + WEIGHTS["industry"] * i_score
        + WEIGHTS["growth"] * g_score
    ) / SUB_WEIGHTS["fundamental"]

    # 综合分 = ai_content * 0.40 + fundamental * 0.60 + risk_penalty
    risk_penalty = r_detail["risk_penalty"]
    final_raw = (
        SUB_WEIGHTS["ai_content"] * ai_content_score
        + SUB_WEIGHTS["fundamental"] * fundamental_score
        + risk_penalty
    )
    final_score = max(0, min(100, int(round(final_raw))))

    # 数据完整度判定（v0.2.1 — oracle 强制打回 #2 修复）
    degraded = []
    if ctx.financials.empty:
        degraded.append("financial")
    if ctx.valuation.empty:
        degraded.append("valuation")
    if ctx.growth.empty:
        degraded.append("growth")
    if ctx.ai_main_business is None:
        degraded.append("industry.ai_main_business")

    # 修复：tier 真实反映 degraded_dimensions 数量
    # L5=全维度齐全 / L4=1维缺 / L3=2维缺 / L2=3维缺 / L1=4+维缺
    degraded_count = len(degraded)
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

    detail = {
        "ts_code": ts_code,
        "weights": WEIGHTS,
        "sub_weights": SUB_WEIGHTS,
        "concept": c_detail,
        "layer": l_detail,
        "financial": f_detail,
        "valuation": v_detail,
        "industry": i_detail,
        "growth": g_detail,
        "risk": r_detail,
        "sub_scores": {
            "ai_content_score": round(ai_content_score, 2),
            "fundamental_score": round(fundamental_score, 2),
            "risk_score": r_score,
        },
        "total_raw": round(final_raw, 2),
        "final": final_score,
        "fallback": {
            "degraded_dimensions": degraded,
            "degraded_count": degraded_count,
            "integration_tier": tier,
        },
        "risk_unassessed_count": len(r_detail.get("unassessed_tags", [])),
        "rules_manifest": dict(ctx.manifest.files),
    }

    return {
        "ts_code": ts_code,
        "score": final_score,
        "layer": layer,
        "ai_content_score": round(ai_content_score, 1),
        "fundamental_score": round(fundamental_score, 1),
        "risk_score": r_score,
        "integration_tier": tier,
        "detail": json.dumps(detail, ensure_ascii=False),
    }


def score_dataframe_multi(
    stocks_df: pd.DataFrame,
    concepts_df: pd.DataFrame,
    ctx: ScoringContext,
) -> pd.DataFrame:
    """批量多维评分。返回 ai_score 表结构 + 三子分列。"""
    # 聚合每只股票的概念集合
    if not concepts_df.empty:
        grouped = concepts_df.groupby("ts_code")["concept"].apply(set).to_dict()
    else:
        grouped = {}
    layers = chain_mod.assign_layers_for_dataframe(stocks_df, concepts_df)

    rows = []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_yyyymmdd = datetime.now(timezone.utc).strftime("%Y%m%d")
    keyword_version = ctx.manifest.describe()

    for ts_code in stocks_df["ts_code"]:
        concepts = grouped.get(ts_code, set())
        layer = layers.get(ts_code)
        result = score_stock_multi(ts_code, concepts, layer, ctx)
        result["keyword_version"] = keyword_version
        result["snapshot_date"] = now_yyyymmdd
        result["scored_at"] = now_iso
        rows.append(result)

    return pd.DataFrame(rows, columns=[
        "ts_code", "score", "layer",
        "ai_content_score", "fundamental_score", "risk_score",
        "integration_tier", "detail",
        "keyword_version", "snapshot_date", "scored_at",
    ])


# ---------- 兼容 v0.1 的 score_dataframe（不删，让旧测试仍能跑） ----------

def score_dataframe(
    stocks_df: pd.DataFrame, concepts_df: pd.DataFrame,
    lib: KeywordLibrary,
) -> pd.DataFrame:
    """兼容 v0.1 调用：2 维评分（仅 concept + layer）。"""
    if not concepts_df.empty:
        grouped = concepts_df.groupby("ts_code")["concept"].apply(set).to_dict()
    else:
        grouped = {}
    layers = chain_mod.assign_layers_for_dataframe(stocks_df, concepts_df)

    rows = []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_yyyymmdd = datetime.now(timezone.utc).strftime("%Y%m%d")
    for ts_code in stocks_df["ts_code"]:
        concepts = grouped.get(ts_code, set())
        layer = layers.get(ts_code)
        c_score, c_detail = _concept_score_v01(concepts, lib)
        l_score, l_detail = _layer_score_v01(layer)
        total = c_score * 0.6 + l_score * 0.4
        final = int(round(total))
        detail = {
            "ts_code": ts_code,
            "weights": {"concept": 0.6, "layer": 0.4},
            "concept": c_detail,
            "layer": l_detail,
            "total_raw": total,
            "final": final,
        }
        rows.append({
            "ts_code": ts_code,
            "score": final,
            "layer": layer,
            "detail": json.dumps(detail, ensure_ascii=False),
            "keyword_version": lib.describe(),
            "snapshot_date": now_yyyymmdd,
            "scored_at": now_iso,
        })
    return pd.DataFrame(rows, columns=[
        "ts_code", "score", "layer", "detail",
        "keyword_version", "snapshot_date", "scored_at",
    ])


def _concept_score_v01(concepts: set[str], lib: KeywordLibrary) -> tuple[float, dict]:
    """v0.1 兼容：核心/边缘概念命中。"""
    if not concepts:
        return 0.0, {"concept_hits": [], "concept_score": 0.0}
    concepts_clean = {str(c).strip() for c in concepts if c}
    core_hits = sorted(concepts_clean & lib.core)
    peripheral_hits = sorted(concepts_clean & lib.peripheral)
    if core_hits:
        score = 100.0
    elif peripheral_hits:
        score = 50.0
    else:
        score = 0.0
    return score, {
        "concept_hits_core": core_hits,
        "concept_hits_peripheral": peripheral_hits,
        "concept_score": score,
    }


def _layer_score_v01(layer: str | None) -> tuple[float, dict]:
    """v0.1 兼容：固定基础分。"""
    base = {"算力": 100.0, "模型": 100.0, "应用": 70.0, "数据": 60.0, "基础设施": 60.0}
    if layer is None:
        return 0.0, {"layer": None, "layer_score": 0.0}
    score = base.get(layer, 0.0)
    return score, {"layer": layer, "layer_score": score}


# ---------- v0.1 兼容入口（不删旧 test_score_stock） ----------

def score_stock(ts_code: str, concepts: set[str], layer: str | None,
                lib: KeywordLibrary) -> dict:
    """v0.1 兼容入口（保持旧测试通过）。"""
    c_score, c_detail = _concept_score_v01(concepts, lib)
    l_score, l_detail = _layer_score_v01(layer)
    total = c_score * 0.6 + l_score * 0.4
    final = int(round(total))
    detail = {
        "ts_code": ts_code,
        "weights": {"concept": 0.6, "layer": 0.4},
        "concept": c_detail,
        "layer": l_detail,
        "total_raw": total,
        "final": final,
    }
    return {
        "ts_code": ts_code,
        "score": final,
        "layer": layer,
        "detail": json.dumps(detail, ensure_ascii=False),
    }