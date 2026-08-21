"""数据清洗模块。

职责：
- 字段标准化（snake_case 兜底）
- 空值处理（显式 None，不静默填充）
- 类型转换（字符串日期 → 标准化 YYYYMMDD）
- 主键清洗（ts_code 统一大写）

oracle 必须修复 #2：财报口径对齐在 storage 层通过 ann_date 显式记录；
清洗层只负责基础类型与缺失值处理。
"""

from __future__ import annotations

import logging
from typing import Iterable

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# 期望字段集（按表）
STOCKS_COLUMNS: tuple[str, ...] = (
    "ts_code", "name", "industry", "list_date", "is_active", "market",
)
STOCK_CONCEPT_COLUMNS: tuple[str, ...] = (
    "ts_code", "concept",
)


def _normalize_ts_code(series: pd.Series) -> pd.Series:
    """统一 ts_code 为大写 + 去空白。"""
    return series.astype(str).str.strip().str.upper()


def _normalize_date(series: pd.Series, fmt: str = "%Y%m%d") -> pd.Series:
    """将日期列标准化为 YYYYMMDD 字符串；无法解析置 None。"""
    def _conv(v):
        if pd.isna(v):
            return None
        s = str(v).strip()
        if not s or s.lower() in ("nan", "none", "nat"):
            return None
        # 已经是 8 位数字
        if len(s) == 8 and s.isdigit():
            return s
        # 尝试解析常见格式
        for try_fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", fmt):
            try:
                import datetime as _dt
                return _dt.datetime.strptime(s, try_fmt).strftime("%Y%m%d")
            except (ValueError, TypeError):
                continue
        return None
    return series.apply(_conv)


def clean_stocks(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 stock_basic 结果。

    - 必需：ts_code, name
    - 推断：market（按 ts_code 前缀：60xx/688x=科创/创业等）
    - 缺失字段补 None
    """
    if df.empty:
        return pd.DataFrame(columns=list(STOCKS_COLUMNS) + ["main_business"])

    df = df.copy()

    # 主键
    if "ts_code" not in df.columns:
        raise ValueError("stock_basic 缺少 ts_code 字段")
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    # 丢掉空字符串 / NaN（normalize 后空串仍是空串，dropna 不会过滤空串）
    df = df[df["ts_code"].notna() & (df["ts_code"] != "")]
    df = df.dropna(subset=["ts_code"])

    # 字段补齐
    for col in STOCKS_COLUMNS:
        if col not in df.columns:
            df[col] = None

    # 日期标准化
    df["list_date"] = _normalize_date(df["list_date"])

    # market 推断（按 ts_code 前缀）
    if df["market"].isna().all():
        df["market"] = df["ts_code"].apply(_infer_market)

    # is_active 默认 1
    df["is_active"] = df["is_active"].fillna(1).astype(int)

    # 主业务留空（v0.5 由 fina_mainbz 填充）
    if "main_business" not in df.columns:
        df["main_business"] = None

    return df[list(STOCKS_COLUMNS) + ["main_business"]]


def _infer_market(ts_code: str) -> str | None:
    """根据 ts_code 前缀推断板块。"""
    if not ts_code:
        return None
    if ts_code.endswith(".SH"):
        code = ts_code.split(".")[0]
        if code.startswith(("600", "601", "603", "605")):
            return "主板(沪)"
        if code.startswith(("688", "689")):
            return "科创板"
    if ts_code.endswith(".SZ"):
        code = ts_code.split(".")[0]
        if code.startswith(("000", "001", "002", "003")):
            return "主板/中小板(深)"
        if code.startswith(("300", "301")):
            return "创业板"
    if ts_code.endswith(".BJ"):
        return "北交所"
    return None


def clean_stock_concept(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 concept_cons 结果，保留 ts_code + concept 两列。

    Tushare 1.4.29 concept_cons 返回字段：ts_code, con_code, con_name, con_weight。
    其中 con_code 才是成分股代码（ts_code 是概念代码），con_name 是股票名。
    本函数负责把 (con_code, con_name) 重命名为 (ts_code, name)，
    然后由调用方把 name 替换为概念名写入 concept 列。
    """
    if df.empty:
        return pd.DataFrame(columns=list(STOCK_CONCEPT_COLUMNS))

    df = df.copy()
    # Tushare 1.4.29：con_code → ts_code（成分股代码），con_name → name（股票名）
    if "con_code" in df.columns and "ts_code" in df.columns:
        # 概念代码列 ts_code 是概念本身（800xxx.TS 格式），不是我们要的股票代码
        df["ts_code"] = df["con_code"]
    elif "ts_code" in df.columns and "con_code" not in df.columns:
        # 兼容旧字段（已在 v0.1.2 之前的内部测试中使用）
        pass
    else:
        raise ValueError("concept_cons 缺少 ts_code/con_code 字段")

    if "ts_code" not in df.columns or "concept" not in df.columns:
        raise ValueError("concept_cons 数据缺少 ts_code 或 concept 字段（concept 应由调用方在清洗前传入）")

    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["concept"] = df["concept"].astype(str).str.strip()
    df = df.dropna(subset=["ts_code", "concept"])
    df = df[df["concept"] != ""]
    df = df.drop_duplicates(subset=["ts_code", "concept"])

    return df[list(STOCK_CONCEPT_COLUMNS)]


def coalesce_columns(df: pd.DataFrame, columns: Iterable[str], default=None):
    """辅助：取第一列非空值（用于财务字段跨表合并）。"""
    cols = [c for c in columns if c in df.columns]
    if not cols:
        return pd.Series([default] * len(df))
    return df[cols].bfill(axis=1).iloc[:, 0].fillna(default)


# ---------- v0.3 新增清洗函数 ----------

# AI 主营关键词（与 config/ai_concept_whitelist.yaml 核心分级保持一致）
AI_BUSINESS_KEYWORDS: tuple[str, ...] = (
    "AI", "人工智能", "智能", "算力", "芯片", "GPU", "大模型", "AIGC",
    "深度学习", "神经网络", "多模态", "机器人", "自动驾驶", "智能驾驶",
    "数据中心", "光模块", "液冷", "服务器", "云计算", "边缘计算",
    "语料", "标注", "算法", "Transformer", "扩散模型", "Agent", "智能体",
)


def clean_daily_basic(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 daily_basic 结果。

    Tushare 返回字段：ts_code, trade_date, close, turnover_rate, pe, pe_ttm, pb,
                      total_share, total_mv, circ_mv
    保留所有字段，统一 ts_code 大写，trade_date 标准化。
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["trade_date"] = _normalize_date(df["trade_date"])
    # 数值列：保留原始，NaN 即可
    for col in ("pe", "pe_ttm", "pb", "total_mv", "turnover_rate"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["ts_code", "trade_date"])
    return df


def clean_fina_indicator(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 fina_indicator 结果。

    Tushare 返回字段：ts_code, ann_date, end_date, eps, ..., roe, grossprofit_margin,
                      netprofit_margin, debt_to_assets, ocfps, or_yoy, netprofit_yoy
    仅保留财务维/成长维/风险维需要的字段。
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["period"] = _normalize_date(df["period"] if "period" in df.columns else df.get("end_date"))
    df["ann_date"] = _normalize_date(df["ann_date"])
    keep = ["ts_code", "period", "ann_date", "roe", "grossprofit_margin",
            "netprofit_margin", "debt_to_assets", "ocfps", "or_yoy", "netprofit_yoy"]
    numeric_cols = ["roe", "grossprofit_margin", "netprofit_margin",
                    "debt_to_assets", "ocfps", "or_yoy", "netprofit_yoy"]
    for col in keep:
        if col not in df.columns:
            df[col] = None
        elif col in numeric_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["ts_code", "period"])
    return df[keep]


def clean_income(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 income 结果。

    Tushare 返回字段：ts_code, ann_date, end_date, ..., revenue, n_income_attr_p
    保留：ts_code, period, ann_date, revenue, n_income_attr_p
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["period"] = _normalize_date(df["period"] if "period" in df.columns else df.get("end_date"))
    df["ann_date"] = _normalize_date(df["ann_date"])
    keep = ["ts_code", "period", "ann_date", "revenue", "n_income_attr_p"]
    numeric_cols = ["revenue", "n_income_attr_p"]
    for col in keep:
        if col not in df.columns:
            df[col] = None
        elif col in numeric_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["ts_code", "period"])
    return df[keep]


def clean_balance(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 balancesheet 结果。

    Tushare 返回字段：ts_code, ann_date, end_date, ..., goodwill, total_assets, total_liab
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["period"] = _normalize_date(df["period"] if "period" in df.columns else df.get("end_date"))
    df["ann_date"] = _normalize_date(df["ann_date"])
    keep = ["ts_code", "period", "ann_date", "goodwill", "total_assets", "total_liab"]
    numeric_cols = ["goodwill", "total_assets", "total_liab"]
    for col in keep:
        if col not in df.columns:
            df[col] = None
        elif col in numeric_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["ts_code", "period"])
    return df[keep]


def clean_fina_mainbz(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 fina_mainbz 结果。

    Tushare 返回字段：ts_code, end_date, bz_item, bz_code, bz_sales, bz_profit, bz_cost, curr_type
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["period"] = _normalize_date(df["period"] if "period" in df.columns else df.get("end_date"))
    keep = ["ts_code", "period", "bz_item", "bz_sales"]
    for col in keep:
        if col not in df.columns:
            df[col] = None
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce") if col == "bz_sales" else df[col]
    df = df.dropna(subset=["ts_code", "period", "bz_item"])
    return df[keep]


def clean_top10_holders(df: pd.DataFrame) -> pd.DataFrame:
    """清洗 top10_holders 结果。

    Tushare 返回字段：ts_code, ann_date, end_date, holder_name, hold_amount, hold_ratio, ...
    """
    if df.empty:
        return df.copy()
    df = df.copy()
    df["ts_code"] = _normalize_ts_code(df["ts_code"])
    df["ann_date"] = _normalize_date(df["ann_date"])
    df["end_date"] = _normalize_date(df["end_date"])
    keep = ["ts_code", "ann_date", "end_date", "holder_name", "hold_amount", "hold_ratio"]
    for col in keep:
        if col not in df.columns:
            df[col] = None
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce") if col in ("hold_amount", "hold_ratio") else df[col]
    df = df.dropna(subset=["ts_code", "ann_date", "holder_name"])
    return df[keep]


def compute_ai_business_ratio(mainbz_df: pd.DataFrame, ts_code: str,
                              keywords: tuple[str, ...] = AI_BUSINESS_KEYWORDS) -> float:
    """计算 AI 主营业务收入占比（v0.3 oracle §1.5）。

    算法：业务名称含 AI 关键词的业务，其 bz_sales 求和 / 全部 bz_sales。
    返回 0.0~1.0，无数据返回 0.0（调用方根据上下文判断是 N/A 还是 0）。
    """
    if mainbz_df.empty:
        return 0.0
    sub = mainbz_df[mainbz_df["ts_code"] == ts_code]
    if sub.empty:
        return 0.0
    total = sub["bz_sales"].sum()
    if total is None or total == 0:
        return 0.0
    # 关键词子串匹配（中文也按子串处理）
    mask = sub["bz_item"].astype(str).apply(
        lambda x: any(kw in x for kw in keywords)
    )
    ai_sum = sub.loc[mask, "bz_sales"].sum()
    ratio = float(ai_sum) / float(total)
    return ratio


def detect_reduction_from_holders(holders_df: pd.DataFrame) -> bool | None:
    """从 top10_holders 时间序列检测大股东减持（v0.3 替代 anns）。

    算法：按 holder_name 分组，比较最新两期的 hold_amount，
          至少 1 个股东减持 > 20% 即视为触发。

    返回：
    - True  至少 1 个大股东减持
    - False 已评估但未减持
    - None  无数据（视为 N/A）
    """
    if holders_df.empty:
        return None
    df = holders_df.copy()
    # 仅保留 hold_amount > 0 的有效记录
    df = df[df["hold_amount"].notna() & (df["hold_amount"] > 0)]
    if df.empty:
        return None
    df = df.sort_values(["holder_name", "ann_date"])
    reductions = 0
    for _, group in df.groupby("holder_name"):
        if len(group) >= 2:
            latest = group.iloc[-1]["hold_amount"]
            prev = group.iloc[-2]["hold_amount"]
            if prev > 0 and latest < prev * 0.8:
                reductions += 1
    return reductions >= 1