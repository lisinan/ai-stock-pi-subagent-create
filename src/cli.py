"""CLI 入口（v0.3 — 8000 积分全量数据接入）。

子命令：
  - ingest  数据采集与入库（Tushare，v0.3 接入 6 个新接口）
  - score   AI 含量评分（v0.3 多维 + 三子分 + 真实数据）
  - report  生成报告
  - all    串行执行 ingest → score → report

oracle ADR-005：主源失败时记录日志并继续，不中断整批。
oracle ADR-006：所有阶段记录时间戳，便于回放。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

from .config import configure_logging, get_config
from .data import cleaner, fetcher, storage
from .industry import chain, scoring
from .report import generator

logger = logging.getLogger(__name__)


# ---------- v0.3: 6 个新接口辅助函数 ----------

def _ingest_financials_for_stocks(
    fet: fetcher.TushareFetcher,
    store: storage.Storage,
    ts_codes: list[str],
    period: str = "20241231",
    progress_every: int = 50,
) -> tuple[int, int]:
    """循环为每家公司拉 fina_indicator + income + balance + fina_mainbz + top10_holders。

    返回 (financials_n, holders_n) — 5 个表的入库总行数。
    单家公司失败不中断：标 N/A + warning。
    """
    fin_total = income_total = balance_total = mainbz_total = holders_total = 0
    n = len(ts_codes)

    # 3 年 CAGR 用
    cagr_periods = ["20221231", "20231231", "20241231"]

    for i, ts_code in enumerate(ts_codes, 1):
        # fina_indicator
        try:
            df_fi = fet.fetch_fina_indicator(ts_code=ts_code, period=period)
            if not df_fi.empty:
                df_fi = cleaner.clean_fina_indicator(df_fi)
                fin_total += store.upsert_fina_indicator(df_fi)
        except fetcher.TushareFetchError as e:
            logger.debug("fina_indicator 失败 %s: %s", ts_code, e)

        # income 多期（用于 CAGR）
        try:
            df_inc = fet.fetch_income_multi_period(ts_code=ts_code, periods=cagr_periods)
            if not df_inc.empty:
                df_inc = cleaner.clean_income(df_inc)
                income_total += store.upsert_income(df_inc)
        except fetcher.TushareFetchError as e:
            logger.debug("income 失败 %s: %s", ts_code, e)

        # balance
        try:
            df_bs = fet.fetch_balancesheet(ts_code=ts_code, period=period)
            if not df_bs.empty:
                df_bs = cleaner.clean_balance(df_bs)
                balance_total += store.upsert_balance(df_bs)
        except fetcher.TushareFetchError as e:
            logger.debug("balance 失败 %s: %s", ts_code, e)

        # fina_mainbz（v0.3 新增：AI 主营占比）
        try:
            df_mb = fet.fetch_fina_mainbz(ts_code=ts_code, period=period)
            if not df_mb.empty:
                df_mb = cleaner.clean_fina_mainbz(df_mb)
                mainbz_total += store.upsert_fina_mainbz(df_mb)
        except fetcher.TushareFetchError as e:
            logger.debug("fina_mainbz 失败 %s: %s", ts_code, e)

        # top10_holders（v0.3 新增：减持检测）
        try:
            df_hd = fet.fetch_top10_holders(ts_code=ts_code)
            if not df_hd.empty:
                df_hd = cleaner.clean_top10_holders(df_hd)
                holders_total += store.upsert_top10_holders(df_hd)
        except fetcher.TushareFetchError as e:
            logger.debug("top10_holders 失败 %s: %s", ts_code, e)

        if i % progress_every == 0 or i == n:
            logger.info(
                "财务 ingest 进度：%d/%d（fin+%d, income+%d, balance+%d, mainbz+%d, holders+%d）",
                i, n, fin_total, income_total, balance_total, mainbz_total, holders_total,
            )

    return fin_total + income_total + balance_total + mainbz_total, holders_total


# ---------- 子命令实现 ----------

def cmd_init() -> int:
    """初始化数据库 schema。"""
    cfg = get_config()
    store = storage.Storage(cfg.db_path)
    store.init_schema()
    logger.info("init: 完成")
    return 0


def cmd_ingest() -> int:
    """数据采集与入库（v0.3 全量数据接入）。

    流程：
    1. stock_basic（L1，一次性）
    2. concept + concept_cons（L1，5 个 AI 概念）
    3. daily_basic（L2，全市场一次性，估值 + 市值 + 换手率）
    4. 663 家 AI 公司循环：fina_indicator + income + balance + fina_mainbz + top10_holders
    """
    cfg = get_config()
    if not cfg.has_tushare_token:
        logger.warning(
            "ingest 跳过：未设置 TUSHARE_TOKEN。请复制 .env.example 为 .env 并填入 token。"
        )
        return 0

    try:
        fet = fetcher.TushareFetcher(
            token=cfg.tushare_token,
            retry_times=cfg.retry_times,
        )
        # 1. stock_basic
        raw_stocks = fet.fetch_stock_basic()
        clean_stocks = cleaner.clean_stocks(raw_stocks)
        store = storage.Storage(cfg.db_path)
        store.init_schema()
        store.upsert_stocks(clean_stocks)
    except fetcher.TushareFetchError as e:
        logger.error("ingest 失败：%s", e)
        return 0

    # 2. 概念拉取
    trade_date = fetcher.resolve_trade_date(fet)
    if trade_date is None:
        logger.warning("ingest：最近 %d 个日历日均无可用 trade_date，跳过概念拉取",
                       fetcher._TRADE_DATE_BACKFILL_DAYS)
        logger.info("ingest: 完成")
        return 0

    AI_KEYWORDS = "人工智能|算力|大模型|光模块|芯片|AIGC|智能驾驶|机器人|数据中心|液冷|多模态"
    MAX_CONCEPTS_PER_RUN = 5

    ai_ts_codes: set[str] = set()
    try:
        concepts = fet.fetch_concepts(trade_date=trade_date)
        if concepts.empty:
            logger.warning("concept 返回空（trade_date=%s）", trade_date)
            logger.info("ingest: 完成")
            return 0
        if "ts_code" not in concepts.columns or "name" not in concepts.columns:
            logger.warning("concept 字段不符合预期：%s", list(concepts.columns))
            logger.info("ingest: 完成")
            return 0
        ai_concepts = concepts[
            concepts["name"].str.contains(AI_KEYWORDS, na=False)
        ]
        logger.info("命中 AI 关键词的概念：%d 个", len(ai_concepts))
        if ai_concepts.empty:
            logger.warning("未命中任何 AI 相关概念")
            logger.info("ingest: 完成")
            return 0

        total_constituents = 0
        for _, row in ai_concepts.head(MAX_CONCEPTS_PER_RUN).iterrows():
            concept_code = row["ts_code"]
            concept_name = row["name"]
            try:
                constituents = fet.fetch_concept_constituents(
                    trade_date=trade_date, concept_code=concept_code
                )
                if constituents.empty:
                    continue
                constituents = constituents.assign(concept=concept_name)
                detail_clean = cleaner.clean_stock_concept(constituents)
                n = store.upsert_stock_concept(detail_clean)
                total_constituents += n
                ai_ts_codes.update(detail_clean["ts_code"].tolist())
            except fetcher.TushareFetchError as e:
                logger.warning("concept_cons 跳过 %s（%s）：%s", concept_code, concept_name, e)
        logger.info("概念拉取完成：累计写入 stock_concept %d 行", total_constituents)
    except fetcher.TushareFetchError as e:
        logger.warning("concept 跳过：%s", e)
        return 0

    # 3. v0.3 新增：daily_basic 全市场估值 + 市值
    try:
        df_db = fet.fetch_daily_basic(trade_date=trade_date)
        if not df_db.empty:
            df_db = cleaner.clean_daily_basic(df_db)
            store.upsert_daily_basic(df_db)
        else:
            logger.warning("daily_basic 返回空，估/市/换手率维度将走 fallback")
    except fetcher.TushareFetchError as e:
        logger.warning("daily_basic 跳过：%s", e)

    # 4. v0.3 新增：循环 663 家 AI 公司拉财务 + 主营 + 大股东
    if ai_ts_codes:
        ts_codes_list = sorted(ai_ts_codes)
        logger.info("开始为 %d 家 AI 公司拉取财务/主营/股东数据...", len(ts_codes_list))
        fin_total, holders_total = _ingest_financials_for_stocks(fet, store, ts_codes_list)
        logger.info(
            "财务 ingest 完成：fin/income/balance/mainbz 共 %d 行, holders %d 行",
            fin_total, holders_total,
        )
    else:
        logger.warning("无 AI 概念归属公司，跳过财务 ingest")

    logger.info("ingest: 完成")
    return 0


def cmd_score() -> int:
    """AI 含量评分（v0.3 — 7 维 + 三子分 + 真实数据）。

    真实数据流：
    - fina_indicator 表 → 财务质量（5 子信号）
    - daily_basic 表 → 估值（PE/PB）+ 行业地位（市值分位）
    - income 表 → 成长性（同比/CAGR）+ 风险（连续亏损、营收低）
    - balance 表 → 风险（商誉）
    - fina_mainbz 表 → 行业地位（AI 主营占比）
    - top10_holders 表 → 风险（减持检测）
    """
    cfg = get_config()
    store = storage.Storage(cfg.db_path)
    store.init_schema()

    stocks = store.read_active_stocks()
    if stocks.empty:
        logger.warning("score 跳过：stocks 表为空，请先 ingest")
        return 0
    concepts = store.read_stock_concept()
    if concepts.empty:
        logger.warning("score 跳过：stock_concept 表为空，请先 ingest")

    total_stocks = len(stocks)
    if not concepts.empty:
        stocks_with_concepts = stocks[stocks["ts_code"].isin(concepts["ts_code"].unique())]
    else:
        stocks_with_concepts = stocks.iloc[0:0]
    excluded = total_stocks - len(stocks_with_concepts)
    logger.info("已纳入 %d 家有 AI 概念归属的公司", len(stocks_with_concepts))
    if excluded > 0:
        logger.info("另有 %d 家无 AI 概念归属，已从评分中剔除", excluded)

    # 加载规则
    manifest = scoring.load_rules()
    logger.info("加载规则：%s", manifest.describe())

    # v0.3 真实数据加载
    ai_ts_codes = stocks_with_concepts["ts_code"].tolist()

    # 财务维（fina_indicator 最新年报）
    fin_df = store.read_fina_indicator(period="20241231")
    fin_filtered = fin_df[fin_df["ts_code"].isin(ai_ts_codes)].copy()
    logger.info("fina_indicator: %d/%d 家有数据", len(fin_filtered), len(ai_ts_codes))

    # 估值维 + 市值（daily_basic 最新一天）
    db_df = store.read_daily_basic(trade_date=trade_date_or_latest(store, default=None))
    db_filtered = db_df[db_df["ts_code"].isin(ai_ts_codes)].copy() if not db_df.empty else db_df
    logger.info("daily_basic: %d/%d 家有数据", len(db_filtered), len(ai_ts_codes))

    # 行业地位维：构造 daily_basic 列以适配 valuation 入参
    val_df = db_filtered[["ts_code", "pe_ttm", "pb", "total_mv"]].copy() if not db_filtered.empty else pd.DataFrame()
    # 计算 PEG（如有 netprofit_yoy）
    inc_df = store.read_income(ts_codes=ai_ts_codes)
    if not val_df.empty and not inc_df.empty:
        # 取最新年报的 netprofit_yoy
        latest_inc = inc_df[inc_df["period"] == "20241231"]
        yoy_map = dict(zip(latest_inc["ts_code"], latest_inc.get("n_income_attr_p", pd.Series(dtype=float))))
        # 实际 PEG = PE / 净利润增速；Tushare 的 netprofit_yoy 是另一字段（在 fina_indicator 里）
        fin_yoy = fin_df[["ts_code", "netprofit_yoy"]].dropna()
        yoy_map = dict(zip(fin_yoy["ts_code"], fin_yoy["netprofit_yoy"]))
        val_df["peg"] = val_df.apply(
            lambda r: (
                r["pe_ttm"] / yoy_map[r["ts_code"]]
                if (r["ts_code"] in yoy_map
                    and pd.notna(r["pe_ttm"]) and r["pe_ttm"] > 0
                    and pd.notna(yoy_map[r["ts_code"]]) and yoy_map[r["ts_code"]] > 0)
                else None
            ),
            axis=1,
        )

    # 成长性维：构造 df with revenue_yoy / netprofit_yoy / revenue_cagr_3y
    growth_df = compute_growth_features(store, ai_ts_codes, fin_filtered)

    # 主营占比（行业地位维）
    mainbz_df = store.read_fina_mainbz(period="20241231")
    ai_main_business: dict[str, float] = {}
    if not mainbz_df.empty:
        for ts_code in ai_ts_codes:
            ai_main_business[ts_code] = cleaner.compute_ai_business_ratio(mainbz_df, ts_code)
        logger.info("fina_mainbz: %d/%d 家有数据", sum(1 for v in ai_main_business.values() if v > 0), len(ai_ts_codes))

    # 风险信号
    risk_signals = build_risk_signals(store, stocks_with_concepts, ai_ts_codes)

    ctx = scoring.ScoringContext(
        manifest=manifest,
        financials=fin_filtered,
        valuation=val_df,
        growth=growth_df,
        ai_main_business=ai_main_business if not mainbz_df.empty else None,
        risk_signals=risk_signals,
    )

    score_df = scoring.score_dataframe_multi(stocks_with_concepts, concepts, ctx)
    store.upsert_ai_score(score_df)
    logger.info("score: 完成 %d 条", len(score_df))
    return 0


def trade_date_or_latest(store: storage.Storage, default: str | None) -> str | None:
    """取 daily_basic 最新 trade_date。"""
    df = store.read_daily_basic(trade_date=None)
    if df.empty:
        return default
    return df["trade_date"].iloc[0]


def compute_growth_features(
    store: storage.Storage,
    ai_ts_codes: list[str],
    fin_filtered: pd.DataFrame,
) -> pd.DataFrame:
    """从 fina_indicator + income 构造成长性维 DataFrame。

    输出：ts_code, revenue_yoy (from or_yoy), netprofit_yoy, revenue_cagr_3y
    """
    rows = []
    for ts_code in ai_ts_codes:
        row: dict = {"ts_code": ts_code}

        # 同比（fina_indicator）
        if not fin_filtered.empty:
            fi = fin_filtered[fin_filtered["ts_code"] == ts_code]
            if not fi.empty:
                row["revenue_yoy"] = fi["or_yoy"].iloc[0]
                row["netprofit_yoy"] = fi["netprofit_yoy"].iloc[0]

        # 3 年 CAGR（income：2022/2023/2024）
        inc = store.read_income(ts_codes=[ts_code])
        if not inc.empty:
            inc_sorted = inc.sort_values("period")
            rev = inc_sorted.set_index("period")["revenue"].to_dict()
            r22 = rev.get("20221231")
            r23 = rev.get("20231231")
            r24 = rev.get("20241231")
            if r22 and r23 and r24 and r22 > 0 and r24 > 0:
                # CAGR = (r24/r22)^(1/2) - 1（2 年跨度 2022→2024）
                row["revenue_cagr_3y"] = ((r24 / r22) ** 0.5 - 1) * 100

        rows.append(row)

    df = pd.DataFrame(rows)
    for col in ("revenue_yoy", "netprofit_yoy", "revenue_cagr_3y"):
        if col not in df.columns:
            df[col] = None
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def build_risk_signals(
    store: storage.Storage,
    stocks_with_concepts: pd.DataFrame,
    ai_ts_codes: list[str],
) -> dict[str, dict]:
    """构造 9 风险标签的 flags dict（v0.3 真实数据）。"""
    risk_signals: dict[str, dict] = {}

    # 取 balance + income + top10_holders 用于风险检测
    balance_df = store.read_balance(period="20241231")
    inc_df = store.read_income(ts_codes=ai_ts_codes)
    holders_df = store.read_top10_holders(ts_codes=ai_ts_codes)

    # 公司名映射（ST 检测）
    name_map = dict(zip(stocks_with_concepts["ts_code"], stocks_with_concepts["name"]))

    for ts_code in ai_ts_codes:
        flags: dict = {}
        name = name_map.get(ts_code, "")

        # ST（oracle P1：基础 L1 直接从 name 判）
        flags["st"] = "ST" in (name or "")

        # 停牌（v0.3：基于 daily_basic turnover_rate；为 0 或 NaN 即视为停牌）
        db_row = store.read_daily_basic()
        if not db_row.empty:
            row = db_row[db_row["ts_code"] == ts_code]
            if not row.empty:
                tv = row["turnover_rate"].iloc[0]
                # 这里简化：turnover_rate 为 0/NaN 视为停牌信号
                if pd.notna(tv):
                    flags["suspension"] = (float(tv) == 0)
                # else: 不写入，CLI 在 score 时默认为 None
            else:
                flags["suspension"] = None
        else:
            flags["suspension"] = None

        # 流动性差（基于 turnover_rate）
        if not db_row.empty and not db_row[db_row["ts_code"] == ts_code].empty:
            tv = db_row[db_row["ts_code"] == ts_code]["turnover_rate"].iloc[0]
            if pd.notna(tv):
                # 换手率 < 0.5% 视为流动性差
                flags["low_liquidity"] = (float(tv) < 0.5)
            else:
                flags["low_liquidity"] = None
        else:
            flags["low_liquidity"] = None

        # 商誉高（balance 表）
        if not balance_df.empty:
            b_row = balance_df[balance_df["ts_code"] == ts_code]
            if not b_row.empty:
                gw = b_row["goodwill"].iloc[0]
                ta = b_row["total_assets"].iloc[0]
                tl = b_row["total_liab"].iloc[0]
                if pd.notna(gw) and pd.notna(ta) and pd.notna(tl):
                    net_asset = float(ta) - float(tl)
                    if net_asset > 0:
                        flags["high_goodwill"] = (float(gw) / net_asset > 0.5)
                    else:
                        flags["high_goodwill"] = False
                else:
                    flags["high_goodwill"] = None
            else:
                flags["high_goodwill"] = None
        else:
            flags["high_goodwill"] = None

        # 营收低（income 表）
        if not inc_df.empty:
            i_row = inc_df[(inc_df["ts_code"] == ts_code) & (inc_df["period"] == "20241231")]
            if not i_row.empty:
                rev = i_row["revenue"].iloc[0]
                flags["low_revenue"] = (pd.notna(rev) and float(rev) < 1e8)
            else:
                flags["low_revenue"] = None
        else:
            flags["low_revenue"] = None

        # 连续亏损（最近 2 期 income.n_income_attr_p < 0）
        if not inc_df.empty:
            inc_ts = inc_df[(inc_df["ts_code"] == ts_code)].sort_values("period", ascending=False)
            if len(inc_ts) >= 2:
                latest_np = inc_ts.iloc[0].get("n_income_attr_p")
                prev_np = inc_ts.iloc[1].get("n_income_attr_p")
                if pd.notna(latest_np) and pd.notna(prev_np):
                    flags["consecutive_loss"] = (float(latest_np) < 0 and float(prev_np) < 0)
                else:
                    flags["consecutive_loss"] = None
            else:
                flags["consecutive_loss"] = None
        else:
            flags["consecutive_loss"] = None

        # 大股东减持（v0.3 用 top10_holders 检测）
        if not holders_df.empty:
            ts_holders = holders_df[holders_df["ts_code"] == ts_code]
            detected = cleaner.detect_reduction_from_holders(ts_holders)
            flags["major_shareholder_reduction"] = detected  # True / False / None
        else:
            flags["major_shareholder_reduction"] = None

        # 审计非标 + 高质押：永久 N/A
        flags["audit_non_standard"] = None
        flags["high_pledge"] = None

        risk_signals[ts_code] = {"name": name, "flags": flags}

    return risk_signals


def cmd_report() -> int:
    """生成报告。"""
    cfg = get_config()
    store = storage.Storage(cfg.db_path)
    score_df = store.read_ai_score()

    lib = scoring.load_keywords()
    out_path = generator.generate_report(
        score_df=score_df,
        output_dir=Path(__file__).resolve().parent.parent / "reports",
        keyword_version=lib.describe(),
    )
    logger.info("report: 完成 → %s", out_path)
    return 0


# ---------- 入口 ----------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="quant-ai-stocks")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="初始化数据库 schema")
    sub.add_parser("ingest", help="数据采集与入库")
    sub.add_parser("score", help="AI 含量评分")
    sub.add_parser("report", help="生成报告")
    sub.add_parser("all", help="init → ingest → score → report 串行执行")
    return p


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.cmd == "init":
        return cmd_init()
    if args.cmd == "ingest":
        return cmd_ingest()
    if args.cmd == "score":
        return cmd_score()
    if args.cmd == "report":
        return cmd_report()
    if args.cmd == "all":
        for fn in (cmd_init, cmd_ingest, cmd_score, cmd_report):
            fn()
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())