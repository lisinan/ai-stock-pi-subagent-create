"""SQLite 入库模块。

职责：
- 建表（按 architecture.md 第 4 节 + oracle 修订意见的新字段）
- 提供 `upsert_*` 系列方法做幂等写入
- 提供只读查询方法给 scoring / report 模块使用

表结构（v0.1，oracle 已审）：
- stocks             含 main_business 字段留空（v0.5 再填）
- stock_concept      含 snapshot_date 字段（oracle ADR-006：可追溯性）
- daily_quote
- financials         含 ann_date 字段（oracle 必须修复 #2：财报口径）
- ai_score           含 keyword_version 字段（oracle 必须修复 #4：词库版本化）
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import pandas as pd

logger = logging.getLogger(__name__)


# ---------- 表 DDL ----------

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stocks (
    ts_code        TEXT PRIMARY KEY,
    name           TEXT,
    industry       TEXT,
    list_date      TEXT,
    is_active      INTEGER,
    main_business  TEXT,        -- 主营/经营范围描述（v0.1 留空，v0.5 由 fina_mainbz 填充）
    market         TEXT         -- 主板/创业板/科创板/北交所（v0.1 由 ts_code 前缀推断）
);

CREATE TABLE IF NOT EXISTS stock_concept (
    ts_code        TEXT,
    concept        TEXT,
    snapshot_date  TEXT,        -- oracle ADR-006：快照日期，便于回放
    PRIMARY KEY (ts_code, concept, snapshot_date)
);

CREATE TABLE IF NOT EXISTS daily_quote (
    ts_code        TEXT,
    trade_date     TEXT,
    close          REAL,
    pct_chg        REAL,
    amount         REAL,
    PRIMARY KEY (ts_code, trade_date)
);

CREATE TABLE IF NOT EXISTS financials (
    ts_code        TEXT,
    period         TEXT,        -- 报告期，如 20241231
    ann_date       TEXT,        -- oracle 必须修复 #2：公告日期（口径对齐用）
    revenue        REAL,
    net_profit     REAL,
    roe            REAL,
    gross_margin   REAL,
    PRIMARY KEY (ts_code, period)
);

-- v0.3 新增表：全市场估值 + 市值（L2 daily_basic）
CREATE TABLE IF NOT EXISTS daily_basic (
    ts_code         TEXT,
    trade_date      TEXT,
    close           REAL,
    turnover_rate   REAL,
    pe              REAL,
    pe_ttm          REAL,
    pb              REAL,
    total_share     REAL,
    total_mv        REAL,        -- 万元
    circ_mv         REAL,
    PRIMARY KEY (ts_code, trade_date)
);

-- v0.3 新增表：财务指标（L2 fina_indicator）
CREATE TABLE IF NOT EXISTS fina_indicator (
    ts_code             TEXT,
    period              TEXT,
    ann_date            TEXT,
    roe                 REAL,
    grossprofit_margin  REAL,
    netprofit_margin    REAL,
    debt_to_assets      REAL,
    ocfps               REAL,
    or_yoy              REAL,
    netprofit_yoy       REAL,
    PRIMARY KEY (ts_code, period)
);

-- v0.3 新增表：利润表（L2 income，多期）
CREATE TABLE IF NOT EXISTS income (
    ts_code             TEXT,
    period              TEXT,
    ann_date            TEXT,
    revenue             REAL,
    n_income_attr_p     REAL,
    PRIMARY KEY (ts_code, period)
);

-- v0.3 新增表：资产负债表（L2 balancesheet）
CREATE TABLE IF NOT EXISTS balance (
    ts_code             TEXT,
    period              TEXT,
    ann_date            TEXT,
    goodwill            REAL,
    total_assets        REAL,
    total_liab          REAL,
    PRIMARY KEY (ts_code, period)
);

-- v0.3 新增表：主营业务构成（L3 fina_mainbz）
CREATE TABLE IF NOT EXISTS fina_mainbz (
    ts_code         TEXT,
    period          TEXT,
    bz_item         TEXT,
    bz_sales        REAL,
    PRIMARY KEY (ts_code, period, bz_item)
);

-- v0.3 新增表：前十大股东（L2 top10_holders，多期）
CREATE TABLE IF NOT EXISTS top10_holders (
    ts_code         TEXT,
    ann_date        TEXT,
    end_date        TEXT,
    holder_name     TEXT,
    hold_amount     REAL,
    hold_ratio      REAL,
    PRIMARY KEY (ts_code, ann_date, holder_name)
);

CREATE TABLE IF NOT EXISTS ai_score (
    ts_code            TEXT PRIMARY KEY,
    score              INTEGER,
    layer              TEXT,
    detail             TEXT,         -- JSON 字符串：各分项明细
    keyword_version    TEXT,         -- oracle 必须修复 #4：词库版本
    snapshot_date      TEXT,         -- 评分时间戳（oracle ADR-006）
    scored_at          TEXT,
    ai_content_score   REAL,         -- v0.2 oracle ADR-016：AI 含量子分
    fundamental_score  REAL,         -- v0.2 oracle ADR-016：基本面质量子分
    risk_score         INTEGER,      -- v0.2 oracle ADR-010：风险子分（独立）
    integration_tier   TEXT          -- v0.2 oracle ADR-017：数据完整度 L1-L5
);

CREATE INDEX IF NOT EXISTS idx_stock_concept_concept ON stock_concept(concept);
CREATE INDEX IF NOT EXISTS idx_financials_period ON financials(period);
CREATE INDEX IF NOT EXISTS idx_ai_score_layer ON ai_score(layer);
CREATE INDEX IF NOT EXISTS idx_ai_score_ai_content ON ai_score(ai_content_score);
CREATE INDEX IF NOT EXISTS idx_ai_score_risk ON ai_score(risk_score);
"""


# ---------- 连接管理 ----------

class Storage:
    """SQLite 存储封装。

    使用方式：
        with Storage(db_path) as store:
            store.upsert_stocks(df)
            df = store.read_active_stocks()
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """获取连接，自动 commit/close。"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_schema(self) -> None:
        """建表（幂等）。"""
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
        logger.info("数据库 schema 已初始化: %s", self.db_path)

    # ---------- 写入 ----------

    def upsert_stocks(self, df: pd.DataFrame) -> int:
        """写入 stocks 表。期望 df 至少含 ts_code/name 列。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "name", "industry", "list_date", "is_active",
            "main_business", "market",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = (
            f"INSERT OR REPLACE INTO stocks ({','.join(cols)}) "
            f"VALUES ({placeholders})"
        )
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_stocks: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_stock_concept(self, df: pd.DataFrame) -> int:
        """写入 stock_concept 表。期望 df 含 ts_code/concept，自动填 snapshot_date。"""
        if df.empty:
            return 0
        df = df.copy()
        if "snapshot_date" not in df.columns:
            df["snapshot_date"] = datetime.now(timezone.utc).strftime("%Y%m%d")
        cols = ["ts_code", "concept", "snapshot_date"]
        rows = [tuple(r) for r in df[cols].itertuples(index=False, name=None)]
        sql = (
            f"INSERT OR REPLACE INTO stock_concept ({','.join(cols)}) "
            f"VALUES (?, ?, ?)"
        )
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_stock_concept: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_ai_score(self, df: pd.DataFrame) -> int:
        """写入 ai_score 表。v0.2 支持三子分 + integration_tier（兼容 v0.1 字段）。"""
        if df.empty:
            return 0
        df = df.copy()
        if "snapshot_date" not in df.columns:
            df["snapshot_date"] = datetime.now(timezone.utc).strftime("%Y%m%d")
        # 兼容 v0.1：缺子分列填 None
        for col in ("ai_content_score", "fundamental_score", "risk_score", "integration_tier"):
            if col not in df.columns:
                df[col] = None
        cols = [
            "ts_code", "score", "layer", "detail",
            "keyword_version", "snapshot_date", "scored_at",
            "ai_content_score", "fundamental_score", "risk_score", "integration_tier",
        ]
        rows = [tuple(r) for r in df[cols].itertuples(index=False, name=None)]
        sql = (
            f"INSERT OR REPLACE INTO ai_score ({','.join(cols)}) "
            f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_ai_score: %d 行", cur.rowcount)
        return cur.rowcount

    # ---------- v0.3 新增表写入 ----------

    def upsert_daily_basic(self, df: pd.DataFrame) -> int:
        """写入 daily_basic 表（全市场估值 + 市值 + 换手率）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "trade_date", "close", "turnover_rate",
            "pe", "pe_ttm", "pb", "total_share", "total_mv", "circ_mv",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO daily_basic ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_daily_basic: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_fina_indicator(self, df: pd.DataFrame) -> int:
        """写入 fina_indicator 表（财务指标）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "period", "ann_date",
            "roe", "grossprofit_margin", "netprofit_margin",
            "debt_to_assets", "ocfps", "or_yoy", "netprofit_yoy",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO fina_indicator ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_fina_indicator: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_income(self, df: pd.DataFrame) -> int:
        """写入 income 表（利润表，多期）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "period", "ann_date", "revenue", "n_income_attr_p",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO income ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_income: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_balance(self, df: pd.DataFrame) -> int:
        """写入 balance 表（资产负债表）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "period", "ann_date", "goodwill", "total_assets", "total_liab",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO balance ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_balance: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_fina_mainbz(self, df: pd.DataFrame) -> int:
        """写入 fina_mainbz 表（主营业务构成）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "period", "bz_item", "bz_sales",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO fina_mainbz ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_fina_mainbz: %d 行", cur.rowcount)
        return cur.rowcount

    def upsert_top10_holders(self, df: pd.DataFrame) -> int:
        """写入 top10_holders 表（前十大股东，多期）。"""
        if df.empty:
            return 0
        cols = [c for c in df.columns if c in {
            "ts_code", "ann_date", "end_date",
            "holder_name", "hold_amount", "hold_ratio",
        }]
        rows = df[cols].itertuples(index=False, name=None)
        placeholders = ",".join(["?"] * len(cols))
        sql = f"INSERT OR REPLACE INTO top10_holders ({','.join(cols)}) VALUES ({placeholders})"
        with self.connect() as conn:
            cur = conn.executemany(sql, rows)
        logger.info("upsert_top10_holders: %d 行", cur.rowcount)
        return cur.rowcount

    # ---------- 读取 ----------

    def read_active_stocks(self) -> pd.DataFrame:
        """读取在市股票。"""
        with self.connect() as conn:
            return pd.read_sql_query(
                "SELECT * FROM stocks WHERE is_active = 1",
                conn,
            )

    def read_stock_concept(self, snapshot_date: str | None = None) -> pd.DataFrame:
        """读取 stock_concept；默认取最新快照。"""
        with self.connect() as conn:
            if snapshot_date is None:
                row = conn.execute(
                    "SELECT MAX(snapshot_date) AS d FROM stock_concept"
                ).fetchone()
                snapshot_date = row["d"] if row and row["d"] else None
            if snapshot_date is None:
                return pd.DataFrame(columns=["ts_code", "concept", "snapshot_date"])
            return pd.read_sql_query(
                "SELECT * FROM stock_concept WHERE snapshot_date = ?",
                conn,
                params=(snapshot_date,),
            )

    def read_ai_score(self) -> pd.DataFrame:
        """读取评分结果。"""
        with self.connect() as conn:
            return pd.read_sql_query("SELECT * FROM ai_score", conn)

    # ---------- v0.3 新增读取方法 ----------

    def read_daily_basic(self, trade_date: str | None = None) -> pd.DataFrame:
        """读取 daily_basic；trade_date 缺省取最新。"""
        with self.connect() as conn:
            if trade_date is None:
                row = conn.execute(
                    "SELECT MAX(trade_date) AS d FROM daily_basic"
                ).fetchone()
                trade_date = row["d"] if row and row["d"] else None
            if trade_date is None:
                return pd.DataFrame()
            return pd.read_sql_query(
                "SELECT * FROM daily_basic WHERE trade_date = ?", conn, params=(trade_date,)
            )

    def read_fina_indicator(self, period: str | None = None) -> pd.DataFrame:
        """读取 fina_indicator；period 缺省取最新。"""
        with self.connect() as conn:
            if period is None:
                row = conn.execute(
                    "SELECT MAX(period) AS d FROM fina_indicator"
                ).fetchone()
                period = row["d"] if row and row["d"] else None
            if period is None:
                return pd.DataFrame()
            return pd.read_sql_query(
                "SELECT * FROM fina_indicator WHERE period = ?", conn, params=(period,)
            )

    def read_income(self, ts_codes: list[str] | None = None) -> pd.DataFrame:
        """读取 income（多期）。ts_codes 缺省取全部。"""
        with self.connect() as conn:
            if ts_codes:
                placeholders = ",".join(["?"] * len(ts_codes))
                return pd.read_sql_query(
                    f"SELECT * FROM income WHERE ts_code IN ({placeholders}) ORDER BY ts_code, period",
                    conn, params=ts_codes,
                )
            return pd.read_sql_query(
                "SELECT * FROM income ORDER BY ts_code, period", conn
            )

    def read_balance(self, period: str | None = None) -> pd.DataFrame:
        """读取 balance；period 缺省取最新。"""
        with self.connect() as conn:
            if period is None:
                row = conn.execute(
                    "SELECT MAX(period) AS d FROM balance"
                ).fetchone()
                period = row["d"] if row and row["d"] else None
            if period is None:
                return pd.DataFrame()
            return pd.read_sql_query(
                "SELECT * FROM balance WHERE period = ?", conn, params=(period,)
            )

    def read_fina_mainbz(self, period: str | None = None) -> pd.DataFrame:
        """读取 fina_mainbz；period 缺省取最新。"""
        with self.connect() as conn:
            if period is None:
                row = conn.execute(
                    "SELECT MAX(period) AS d FROM fina_mainbz"
                ).fetchone()
                period = row["d"] if row and row["d"] else None
            if period is None:
                return pd.DataFrame()
            return pd.read_sql_query(
                "SELECT * FROM fina_mainbz WHERE period = ?", conn, params=(period,)
            )

    def read_top10_holders(self, ts_codes: list[str] | None = None) -> pd.DataFrame:
        """读取 top10_holders（多期）。ts_codes 缺省取全部。"""
        with self.connect() as conn:
            if ts_codes:
                placeholders = ",".join(["?"] * len(ts_codes))
                return pd.read_sql_query(
                    f"SELECT * FROM top10_holders WHERE ts_code IN ({placeholders}) ORDER BY ts_code, ann_date",
                    conn, params=ts_codes,
                )
            return pd.read_sql_query(
                "SELECT * FROM top10_holders ORDER BY ts_code, ann_date", conn
            )