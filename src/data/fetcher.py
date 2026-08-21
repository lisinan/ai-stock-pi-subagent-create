"""Tushare 数据采集模块（v0.3 — 8000 积分全量接入）。

职责：
- 封装 Tushare API 调用（v0.1.2 基础 + v0.3 新增 6 个接口）
- 应用限流（每次请求 sleep 0.3 秒）
- 指数退避重试 3 次（oracle ADR-005 三级降级）

按 oracle 必须修复 #1，本版本**不**调用无权限接口：
- anns（公告接口，5000 分及以上才可用，本用户 8000 分但 anns 接口名已改）
- 质押接口（高积分，本用户无权限）

================================================================================
Tushare 1.4.29 API 变更说明（v0.1.2 适配）
================================================================================
Tushare 在 1.4.29 调整了 concept 类接口：

| 旧接口（v0.1.1）                | 新接口（v0.1.2）                          | 必填参数                |
|----------------------------------|--------------------------------------------|--------------------------|
| pro.concept()                    | pro.concept(trade_date=YYYYMMDD)           | trade_date               |
| pro.concept_detail(id=CODE)      | pro.concept_cons(concept_code=CODE,        | trade_date, concept_code |
|                                  |                       trade_date=YYYYMMDD) |                          |

================================================================================
v0.3 新增 6 个接口（基于用户 8000 积分实测可用）
================================================================================
- daily_basic        (2000 分) — 全市场估值 + 市值 + 换手率（一次性）
- fina_indicator     (2000 分) — 单家财务指标（ROE/毛利率/同比等）
- income             (2000 分) — 单家利润表（营收/净利润）
- balancesheet       (2000 分) — 单家资产负债表（商誉/总资产）
- fina_mainbz        (5000 分) — 单家主营业务构成
- top10_holders      (2000 分) — 单家前十大股东（替代 anns 减持检测）

不可用接口：anns（接口名变更）、质押接口（无权限）— 永久 N/A。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable

import pandas as pd

logger = logging.getLogger(__name__)


# Tushare 1.4.29 接口要求的最新 trade_date 候选窗口（处理周末/节假日）
_TRADE_DATE_BACKFILL_DAYS = 3


class TushareFetchError(Exception):
    """Tushare 调用失败（含重试耗尽）。"""


class TushareFetcher:
    """Tushare Pro 数据获取器。

    使用方式：
        fetcher = TushareFetcher(token="...", retry_times=3)
        df = fetcher.fetch_stock_basic()
        df = fetcher.fetch_concepts(trade_date="20240820")
        df = fetcher.fetch_concept_constituents(trade_date="20240820", concept_code="TS...")
        df = fetcher.fetch_daily_basic(trade_date="20240820")
        df = fetcher.fetch_fina_indicator(ts_code="688256.SH", period="20241231")
        ...
    """

    # 请求间隔：60 / 200 ≈ 0.3 秒
    DEFAULT_SLEEP_SEC = 0.3

    def __init__(self, token: str, retry_times: int = 3, sleep_sec: float = DEFAULT_SLEEP_SEC):
        if not token:
            raise TushareFetchError("Tushare token 为空；请设置 TUSHARE_TOKEN 环境变量")
        self._token = token
        self._retry_times = max(1, retry_times)
        self._sleep_sec = sleep_sec
        self._pro = self._init_client(token)

    @staticmethod
    def _init_client(token: str) -> Any:
        """延迟导入 tushare，便于在缺少依赖时给出友好报错。"""
        try:
            import tushare as ts
        except ImportError as e:
            raise TushareFetchError(
                "缺少依赖 tushare；请运行 `pip install tushare`"
            ) from e
        pro = ts.pro_api(token)
        return pro

    def _with_retry(self, fn: Callable[..., pd.DataFrame], *args, **kwargs) -> pd.DataFrame:
        """指数退避重试包装。"""
        last_err: Exception | None = None
        for attempt in range(1, self._retry_times + 1):
            try:
                df = fn(*args, **kwargs)
                time.sleep(self._sleep_sec)
                return df
            except Exception as e:  # noqa: BLE001 — Tushare 异常类型多，统一捕获
                last_err = e
                wait = 2 ** (attempt - 1)
                logger.warning(
                    "Tushare 调用失败（第 %d/%d 次）：%s；%d 秒后重试",
                    attempt, self._retry_times, e, wait,
                )
                time.sleep(wait)
        raise TushareFetchError(f"重试 {self._retry_times} 次后仍失败：{last_err}")

    def _empty_daily_basic(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "trade_date", "close", "turnover_rate", "volume_ratio",
            "pe", "pe_ttm", "pb", "ps", "ps_ttm", "dv_ratio",
            "total_share", "total_mv", "circ_mv",
        ])

    def _empty_fina_indicator(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "period", "ann_date",
            "roe", "grossprofit_margin", "netprofit_margin",
            "debt_to_assets", "ocfps",
            "or_yoy", "netprofit_yoy",
        ])

    def _empty_income(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "period", "ann_date",
            "revenue", "n_income_attr_p",
        ])

    def _empty_balance(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "period", "ann_date",
            "goodwill", "total_assets", "total_liab",
        ])

    def _empty_mainbz(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "period", "bz_item", "bz_sales",
        ])

    def _empty_holders(self) -> pd.DataFrame:
        return pd.DataFrame(columns=[
            "ts_code", "ann_date", "end_date",
            "holder_name", "hold_amount", "hold_ratio",
        ])

    # ---------- L1: 基础接口（v0.1.2 已有） ----------

    def fetch_stock_basic(self) -> pd.DataFrame:
        """全市场股票列表。

        返回字段：ts_code, symbol, name, area, industry, market, list_date 等（Tushare 全字段）
        v0.1 不取主营描述（依赖 fina_mainbz，权限门槛高）。
        """
        logger.info("拉取 stock_basic...")
        df = self._with_retry(self._pro.stock_basic, list_status="L")
        expected = {"ts_code", "name", "industry", "list_date"}
        missing = expected - set(df.columns)
        if missing:
            logger.warning("stock_basic 返回缺少字段：%s", missing)
        if "is_active" not in df.columns:
            df["is_active"] = 1
        return df

    def fetch_concepts(self, trade_date: str) -> pd.DataFrame:
        """概念列表（按 trade_date 快照）。

        Tushare 1.4.29：必须传 trade_date 参数。
        返回字段：ts_code, name
        """
        logger.info("拉取 concept (trade_date=%s)...", trade_date)
        df = self._with_retry(self._pro.concept, trade_date=trade_date)
        if df is None or df.empty:
            logger.warning("concept 返回空（trade_date=%s，可能是节假日/非交易日）", trade_date)
            return pd.DataFrame(columns=["ts_code", "name"])
        expected = {"ts_code", "name"}
        missing = expected - set(df.columns)
        if missing:
            logger.warning("concept 返回缺少字段：%s（实际: %s）", missing, list(df.columns))
        return df

    def fetch_concept_constituents(self, trade_date: str, concept_code: str) -> pd.DataFrame:
        """某概念下的成分股（按 trade_date 快照）。

        Tushare 1.4.29：旧 concept_detail 已弃用，改名 concept_cons。
        返回字段：ts_code, con_code, con_name, con_weight
        """
        logger.info("拉取 concept_cons: %s (trade_date=%s)...", concept_code, trade_date)
        df = self._with_retry(
            self._pro.concept_cons,
            trade_date=trade_date,
            concept_code=concept_code,
        )
        if df is None or df.empty:
            logger.warning(
                "concept_cons 返回空 (concept_code=%s, trade_date=%s)",
                concept_code,
                trade_date,
            )
            return pd.DataFrame(
                columns=["ts_code", "con_code", "con_name", "con_weight"]
            )
        expected = {"ts_code", "con_code", "con_name"}
        missing = expected - set(df.columns)
        if missing:
            logger.warning(
                "concept_cons 返回缺少字段：%s（实际: %s）",
                missing,
                list(df.columns),
            )
        return df

    # ---------- L2: 估值 + 市值（v0.3 新增） ----------

    def fetch_daily_basic(self, trade_date: str) -> pd.DataFrame:
        """全市场 daily_basic（估值 + 市值 + 换手率，一次性）。

        v0.3：2000 分接口，全市场 ~5541 行 / 0.32s
        返回字段：ts_code, trade_date, close, turnover_rate, volume_ratio,
                  pe, pe_ttm, pb, ps, ps_ttm, dv_ratio, total_share, total_mv, circ_mv

        oracle ADR-014：池内分位数默认，pe/pb 在 663 家 AI 公司池内计算分位。
        """
        logger.info("拉取 daily_basic (trade_date=%s)...", trade_date)
        df = self._with_retry(self._pro.daily_basic, trade_date=trade_date)
        if df is None or df.empty:
            logger.warning("daily_basic 返回空（trade_date=%s）", trade_date)
            return self._empty_daily_basic()
        return df

    # ---------- L2: 单家财务接口（v0.3 新增） ----------

    def fetch_fina_indicator(
        self, ts_code: str, period: str = "20241231", report_type: str = "1"
    ) -> pd.DataFrame:
        """财务指标（ROE / 毛利率 / 净利率 / 资产负债率 / 经营现金流 / 同比）。

        v0.3：2000 分接口，0.08s/家
        period 默认 20241231（最新年报），report_type=1（年报口径）

        oracle 必须修复 #2：财报口径必须统一取最新已披露年报。
        """
        logger.debug("拉取 fina_indicator: %s period=%s", ts_code, period)
        df = self._with_retry(
            self._pro.fina_indicator,
            ts_code=ts_code, period=period, report_type=report_type,
        )
        if df is None or df.empty:
            logger.debug("fina_indicator 空: %s", ts_code)
            return self._empty_fina_indicator()
        return df

    def fetch_income(
        self, ts_code: str, period: str = "20241231", report_type: str = "1"
    ) -> pd.DataFrame:
        """利润表（营收 + 归母净利润 + EPS）。

        v0.3：2000 分接口
        用于：财务维（营收绝对值）+ 风险维（连续亏损）+ 成长维（同比/CAGR）。
        """
        logger.debug("拉取 income: %s period=%s", ts_code, period)
        df = self._with_retry(
            self._pro.income,
            ts_code=ts_code, period=period, report_type=report_type,
        )
        if df is None or df.empty:
            logger.debug("income 空: %s", ts_code)
            return self._empty_income()
        return df

    def fetch_income_multi_period(
        self, ts_code: str, periods: list[str]
    ) -> pd.DataFrame:
        """多年期 income 批量拉取（用于 3 年 CAGR 计算）。

        v0.3 性能优化：减少重试 sleep 开销。
        """
        rows = []
        for period in periods:
            try:
                df = self.fetch_income(ts_code=ts_code, period=period)
                if not df.empty:
                    rows.append(df.iloc[0].to_dict())
            except TushareFetchError as e:
                logger.warning("income 多期拉取跳过 %s period=%s: %s", ts_code, period, e)
        if not rows:
            return self._empty_income()
        return pd.DataFrame(rows)

    def fetch_balancesheet(
        self, ts_code: str, period: str = "20241231", report_type: str = "1"
    ) -> pd.DataFrame:
        """资产负债表（商誉 / 总资产 / 总负债）。

        v0.3：2000 分接口
        用于风险维：商誉/净资产 > 50% 触发扣分。
        """
        logger.debug("拉取 balancesheet: %s period=%s", ts_code, period)
        df = self._with_retry(
            self._pro.balancesheet,
            ts_code=ts_code, period=period, report_type=report_type,
        )
        if df is None or df.empty:
            logger.debug("balancesheet 空: %s", ts_code)
            return self._empty_balance()
        return df

    # ---------- L3: 主营业务 + 大股东（v0.3 新增） ----------

    def fetch_fina_mainbz(self, ts_code: str, period: str = "20241231") -> pd.DataFrame:
        """主营业务构成（业务名称 + 收入占比）。

        v0.3：5000 分接口，13 行/家
        用于行业地位维：AI 主营占比（关键词匹配）。
        """
        logger.debug("拉取 fina_mainbz: %s period=%s", ts_code, period)
        df = self._with_retry(
            self._pro.fina_mainbz, ts_code=ts_code, period=period,
        )
        if df is None or df.empty:
            logger.debug("fina_mainbz 空: %s", ts_code)
            return self._empty_mainbz()
        return df

    def fetch_top10_holders(self, ts_code: str) -> pd.DataFrame:
        """前十大股东（替代 anns 减持公告）。

        v0.3：2000 分接口，~242 行/家（多期）
        用于风险维：股东减持检测（按 ann_date 时间序列对比 hold_amount 下降 > 20%）。
        """
        logger.debug("拉取 top10_holders: %s", ts_code)
        df = self._with_retry(self._pro.top10_holders, ts_code=ts_code)
        if df is None or df.empty:
            logger.debug("top10_holders 空: %s", ts_code)
            return self._empty_holders()
        return df


# ---------- trade_date 选择工具 ----------

def resolve_trade_date(fetcher: TushareFetcher, today: datetime | None = None) -> str | None:
    """选择一个有数据的 trade_date（YYYYMMDD 字符串）。

    Tushare 1.4.29 的 concept / concept_cons 接口必须传 trade_date。
    为处理周末/节假日，从 today 往前回溯最多 _TRADE_DATE_BACKFILL_DAYS 天，
    取第一个非空返回。

    返回 None 表示 _TRADE_DATE_BACKFILL_DAYS 天内都没有数据。
    """
    if today is None:
        today = datetime.now()

    for offset in range(_TRADE_DATE_BACKFILL_DAYS):
        candidate = (today - timedelta(days=offset)).strftime("%Y%m%d")
        try:
            df = fetcher.fetch_concepts(trade_date=candidate)
            if df is not None and not df.empty:
                logger.info("resolve_trade_date: 选择 %s", candidate)
                return candidate
        except TushareFetchError as e:
            logger.warning("resolve_trade_date: %s 失败：%s", candidate, e)
            continue
    logger.warning("resolve_trade_date: 最近 %d 天均无数据", _TRADE_DATE_BACKFILL_DAYS)
    return None