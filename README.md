# 量化 AI 产业链投研分析系统

A 股 AI 产业链公司投研分析工具。**仅用于研究学习，不构成任何投资建议。**

## 子代理编排

| 角色 | 代理 | 模型 | 职责 |
|---|---|---|---|
| 🏛️ 架构师 | `quant-architect` | deepseek-v4-pro | 整体架构、模块边界、技术选型 |
| 🔮 决策顾问 | `oracle` | deepseek-v4-pro | 架构与策略决策咨询 |
| 🔬 调研员 | `researcher` | deepseek-v4-flash | 广度调研、产业链分析 |
| 🔧 工程师 | `worker` / `data-engineer` | minimax-M3 | 代码与数据落地 |
| ✅ 验收员 | `reviewer` | minimax-M3 | 代码/产物验收 |
| ⚖️ 合规员 | `compliance-officer` | minimax-M3 | A 股合规审查 |
| 🔍 侦察员 | `scout` | minimax-M3 | 代码与数据现状扫描 |

## 启动

```bash
# 1. 复制环境变量模板
cp .env.example .env
# 编辑 .env 填入 TUSHARE_TOKEN

# 2. 安装依赖
pip install -r requirements.txt

# 3. 跑数据管道
python -m src.cli init       # 初始化数据库
python -m src.cli ingest     # 拉取 Tushare 数据（需 token）
python -m src.cli score      # AI 含量评分
python -m src.cli report     # 生成 reports/ai-stocks-<date>.md

# 或一键跑
python -m src.cli all
```

## 目录结构

```
quant-ai-stocks/
├── .pi/
│   ├── settings.json            # 项目级 subagents 配置
│   └── agents/                  # 项目级自定义代理
│       ├── quant-architect.md
│       ├── compliance-officer.md
│       └── data-engineer.md
├── architecture.md              # 系统架构（由 quant-architect 生成）
├── plans/                       # 阶段性方案 + 交付摘要
│   ├── architecture-v0.1.md
│   ├── oracle-review.md
│   └── worker-handoff.md
├── src/                         # 源代码
│   ├── config.py                # 配置（从环境变量读 token，不硬编码）
│   ├── cli.py                   # CLI 入口（init/ingest/score/report/all）
│   ├── data/
│   │   ├── fetcher.py           # Tushare 调用 + 限流 + 重试
│   │   ├── cleaner.py           # 字段标准化
│   │   └── storage.py           # SQLite 入库
│   ├── industry/
│   │   ├── chain.py             # 五层产业链固定映射
│   │   ├── scoring.py           # AI 含量评分（2 维：概念60% + 层级40%）
│   │   └── keywords.yaml        # 词库（版本化、SHA256）
│   └── report/
│       └── generator.py         # Markdown 报告 + 免责声明
├── tests/                       # 35 个单测
├── data/                        # 本地数据（gitignore）
├── reports/                     # 投研报告
├── .env.example                 # TUSHARE_TOKEN 模板
├── requirements.txt
└── README.md
```

## 评分方法（v0.1）

按 oracle 审核意见，v0.1 砍到 **2 个维度**：

| 维度 | 权重 | 说明 |
|---|---|---|
| 概念归属 | 60% | 命中 AI 核心概念（人工智能/算力/GPU 等）记 100；命中边缘概念（云计算/金融科技 等）记 50 |
| 产业链层级 | 40% | 固定映射表分到算力/模型/应用/数据/基础设施；算力/模型层基础分 100，其他层 60-70 |

总分 = 0.6 × 概念分 + 0.4 × 层级分，四舍五入到 0-100 整数。

**v0.1 暂未使用** Tushare 的「主营业务」「公告」接口（普通用户积分门槛不足，oracle 必须修复 #1），留到 v0.5。

## 工作流

### A. `/quant-design` — 架构设计
```
quant-architect → oracle 审核 → worker 实现 → reviewer 验收
```

### B. `/quant-research` — 产业链研究
```
researcher 调研 → oracle 筛选评分 → data-engineer 入库 → researcher 报告 → compliance-officer 审查
```

### C. `/quant-review` — 多角度验收
并行：
- reviewer：代码质量
- reviewer：测试覆盖
- compliance-officer：合规

## A 股合规声明

本系统产出仅供内部研究学习，**不构成任何投资建议**。
所有数据来源于公开渠道（Tushare、AkShare、巨潮资讯网等）。
历史回测结果不代表未来收益。
投资有风险，入市需谨慎。

## 测试

```bash
pytest tests/ -v
```