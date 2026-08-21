"""配置与环境模块。

职责：
- 从环境变量读取 Tushare token、数据库路径、限流参数等敏感/可调配置
- 绝不硬编码任何凭证
- 提供单例 `get_config()` 供其他模块复用

注意：
- `.env` 文件不提交进 git（已在 .gitignore），本模块通过 python-dotenv 自动加载
- 调用方应使用 `get_config()`，避免散落的 `os.environ.get` 调用
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# 在导入时就加载 .env（位于项目根）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Config:
    """运行时配置（不可变，避免被中间流程改坏）。"""

    tushare_token: str | None
    db_path: Path
    rate_limit_per_min: int
    retry_times: int
    log_level: str
    keywords_version: str

    @property
    def has_tushare_token(self) -> bool:
        return bool(self.tushare_token)


def _load_config() -> Config:
    """从环境变量装配 Config。

    所有字段均有合理默认值，缺凭证不会让模块挂掉（CLI 会在 ingest 阶段报错）。"""
    tushare_token = os.environ.get("TUSHARE_TOKEN")
    if not tushare_token:
        logger.warning(
            "未检测到 TUSHARE_TOKEN 环境变量；ingest 阶段将无法调用 Tushare 接口。"
            "请复制 .env.example 为 .env 并填入 token。"
        )

    db_path = Path(
        os.environ.get("QUANT_DB_PATH", str(_PROJECT_ROOT / "data" / "quant.db"))
    )
    # 确保父目录存在
    db_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        rate_limit = int(os.environ.get("TUSHARE_RATE_LIMIT", "200"))
    except ValueError:
        rate_limit = 200

    try:
        retry_times = int(os.environ.get("TUSHARE_RETRY_TIMES", "3"))
    except ValueError:
        retry_times = 3

    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()

    # 关键词库版本由 scoring 模块在加载时计算并覆盖；此处保留占位
    return Config(
        tushare_token=tushare_token,
        db_path=db_path,
        rate_limit_per_min=rate_limit,
        retry_times=retry_times,
        log_level=log_level,
        keywords_version="unknown",
    )


@lru_cache(maxsize=1)
def get_config() -> Config:
    """单例获取 Config（lru_cache 保证全局唯一实例）。"""
    return _load_config()


def configure_logging(level: str | None = None) -> None:
    """统一配置根 logger。CLI 入口调用一次即可。"""
    resolved = (level or get_config().log_level).upper()
    logging.basicConfig(
        level=resolved,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )