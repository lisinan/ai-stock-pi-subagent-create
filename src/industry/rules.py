"""v0.2 规则加载器。

加载 config/ 下所有 yaml 文件并计算组合 SHA256，作为 keyword_version。
所有规则文件必须带 version + updated_at 字段。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# config 目录路径（项目根 / config/）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = _PROJECT_ROOT / "config"

# 必须加载的 6 个规则文件（按文件名排序）
RULES_FILES: tuple[str, ...] = (
    "ai_concept_whitelist.yaml",
    "financial_thresholds.yaml",
    "growth_thresholds.yaml",
    "layer_rules.yaml",
    "risk_rules.yaml",
    "valuation_thresholds.yaml",
)


@dataclass(frozen=True)
class RulesManifest:
    """全部规则的加载结果（不可变，加载后锁定）。"""

    version: str
    sha256: str
    files: dict[str, str]  # filename -> raw content sha256[:12]
    data: dict[str, dict] = field(default_factory=dict)

    def describe(self) -> str:
        return f"v0.2-{self.sha256[:12]}"

    def file_hash(self, name: str) -> str:
        """单个文件的 SHA256 前 12 位（用于 detail.rules_manifest）。"""
        return self.files.get(name, "")


def load_rules(config_dir: Path = CONFIG_DIR) -> RulesManifest:
    """加载 config/ 下所有规则文件并锁定组合 SHA256。

    缺失必填文件抛 FileNotFoundError（避免静默使用空规则）。
    """
    config_dir = Path(config_dir)
    if not config_dir.exists():
        raise FileNotFoundError(f"config 目录不存在：{config_dir}")

    file_hashes: dict[str, str] = {}
    file_contents: dict[str, dict] = {}

    for fname in RULES_FILES:
        path = config_dir / fname
        if not path.exists():
            raise FileNotFoundError(f"规则文件不存在：{path}")
        raw = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw) or {}
        file_hashes[fname] = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        file_contents[fname] = data
        logger.debug("加载规则：%s (sha256[:12]=%s)", fname, file_hashes[fname])

    # 组合 SHA256：按文件名排序拼接 hash
    combined = "".join(file_hashes[f] for f in sorted(file_hashes.keys()))
    combined_sha = hashlib.sha256(combined.encode("utf-8")).hexdigest()

    # 提取版本号：取 ai_concept_whitelist 的 version 作为整体版本
    main_version = str(
        file_contents.get("ai_concept_whitelist.yaml", {}).get("version", "0.0.0")
    )

    return RulesManifest(
        version=main_version,
        sha256=combined_sha,
        files=file_hashes,
        data=file_contents,
    )


def get_rules_data(manifest: RulesManifest, file_key: str) -> dict:
    """按文件名 key 取规则数据。"""
    # 支持 "ai_concept_whitelist" 或 "ai_concept_whitelist.yaml"
    if not file_key.endswith(".yaml"):
        file_key = f"{file_key}.yaml"
    return manifest.data.get(file_key, {})