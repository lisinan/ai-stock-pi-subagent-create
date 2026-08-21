# A 股 AI 产业链投研分析系统 — v0.1 架构方案

> 版本：v0.1（最小可行版本）
> 作者：quant-architect
> 状态：草案，待 oracle 审核
> 适用范围：内部研究学习，**不构成任何投资建议**

---

## 1. 整体架构图

v0.1 采用**单机、批处理、管道式（Pipeline）**架构，所有模块在同一 Python 进程内按阶段顺序执行，通过 SQLite 作为中间持久化边界解耦各阶段。不引入消息队列、不做流式、不做 Web 服务。

```mermaid
flowchart LR
    subgraph Ingest["数据采集层"]
        TS[Tushare Pro API]
        AK[AkShare 备选]
    end

    subgraph Store["数据存储层"]
        SQLITE[(SQLite<br/>data/quant.db)]
    end

    subgraph Process["处理层"]
        CLEAN[数据清洗/标准化]
        SCORE[AI 含量评分引擎]
    end

    subgraph Report["报告层"]
        RPT[Markdown 报告生成器]
        DISC[合规免责声明]
    end

    TS --> CLEAN
    AK -.备选.-> CLEAN
    CLEAN --> SQLITE
    SQLITE --> SCORE
    SCORE --> RPT
    RPT --> DISC
    DISC --> MD[(reports/*.md)]
```

管道阶段：`采集 → 清洗 → 入库 → 评分 → 报告`。每阶段一个独立 Python 模块，单进程串行执行，通过 CLI 入口（如 `python -m src.cli ingest` / `score` / `report`）逐段运行，便于失败重跑与人工检查中间产物。

---

## 2. 模块边界

| 模块 | 目录（建议） | 输入 | 输出 | 依赖 |
|---|---|---|---|---|
| 配置与环境 | `src/config.py` | 环境变量（`TUSHARE_TOKEN` 等） | 配置对象 | 无 |
| 数据采集 | `src/data/fetcher.py` | Tushare/AkShare 凭证、股票列表请求参数 | 原始 DataFrame | 配置、tushare/akshare |
| 数据清洗 | `src/data/cleaner.py` | 原始 DataFrame | 标准化 DataFrame（字段映射、去重、类型转换） | fetcher 输出 |
| 数据入库 | `src/data/storage.py` | 标准化 DataFrame + 目标表名 | SQLite 写入结果、主键冲突处理 | sqlite3、清洗输出 |
| 产业链分层 | `src/industry/chain.py` | 股票列表 + 概念/行业分类 | 五层分类映射 + 每层公司清单 | 入库后的基础表 |
| AI 含量评分 | `src/industry/scoring.py` | 公司基本信息 + 主营描述 + 公告关键词 | 0–100 的 AI 含量分 + 打分明细 | 清洗后的公司描述字段 |
| 报告生成 | `src/report/generator.py` | 评分结果 + 财务指标表 | Markdown 报告 | 评分、财务表 |
| CLI 入口 | `src/cli.py` | 子命令（ingest/score/report） | 阶段执行结果、日志 | 以上全部 |

**模块边界约定**：评分引擎只读库、只写评分结果表；报告层只读、不写库；采集层不感知评分逻辑。任何模块不得硬编码 Token（仅 `config.py` 从 `os.environ.get("TUSHARE_TOKEN")` 读取）。

---

## 3. 数据流图

```
Tushare Pro
   │  stock_basic(全市场列表)
   │  concept / concept_detail / index_member(AI 概念与成分)
   │  daily(最新行情)
   │  fina_indicator / income / balancesheet(最新一期财报)
   ▼
[数据清洗] 字段映射、去空、类型转换、交易日对齐、财报期次统一
   ▼
[SQLite 入库]  upsert，以 ts_code + 数据日期为唯一键
   ▼
[产业链分层] 五层归类(算力/模型/应用/数据/基础设施)
   ▼
[AI 含量评分] 规则 + 关键词打分(0-100)，落 scoring 表
   ▼
[报告生成] 清单 + AI 含量分 + 关键财务指标 + 免责声明
   ▼
reports/ai-stocks-<date>.md
```

关键数据实体流转：
- `stock_basic` → `stocks` 表（基本信息）
- `concept` / `concept_detail` → `concepts`、`stock_concept` 表（AI 概念归属）
- `daily` → `daily_quote` 表（最新行情）
- `fina_indicator` / `income` → `financials` 表（最新一期财报关键字段）
- 评分引擎 → `ai_score` 表（AI 含量分 + 分项明细）

---

## 4. 技术选型

| 项 | 选择 | Trade-off / 理由 |
|---|---|---|
| Python 版本 | **3.11+** | 稳定、类型提示成熟，pandas/tushare 支持好；团队学习成本低 |
| 数据获取 | **Tushare Pro**（首选） | 字段全、稳定；付费、需 token、普通用户限流（约 200 次/分钟）；数据仅供个人研究 |
| 备选源 | **AkShare**（备选） | 开源免费、无需 token；接口偶发变更、限流、字段较散 |
| 数据处理 | **pandas** | 事实标准、社区活跃、DataFrame 与 Tushare 返回格式天然契合 |
| 数据库 | **SQLite（stdlib `sqlite3`）** | 零部署、单机够用、版本可控；并发写弱（v0.1 无并发需求）；数据已 gitignore |
| HTTP 重试 | **requests + 指数退避** | 可控限流与重试；轻量，不引入重型框架 |
| 环境变量 | **python-dotenv**（读 `.env`，token 不硬编码） | 本地开发友好；`.env` 已在 .gitignore |
| 测试 | **pytest** | 社区标准；对评分逻辑做单测 |
| 日志 | **stdlib `logging`** | 无需额外依赖；记录采集失败/重试，不静默忽略 |

**SQLite 表结构草案**（v0.1，字段按 Tushare 官方字段名保留，便于对照）：

```sql
-- 股票基本信息
CREATE TABLE stocks (
    ts_code     TEXT PRIMARY KEY,   -- 如 688256.SH
    name        TEXT,
    industry    TEXT,               -- 所属行业
    list_date   TEXT,
    is_active   INTEGER             -- 是否在市
);

-- AI 概念归属（多对多）
CREATE TABLE stock_concept (
    ts_code     TEXT,
    concept     TEXT,               -- AI 相关概念名，如 "人工智能""算力""光模块"
    PRIMARY KEY (ts_code, concept)
);

-- 最新行情
CREATE TABLE daily_quote (
    ts_code     TEXT,
    trade_date  TEXT,
    close       REAL,
    pct_chg     REAL,               -- 涨跌幅
    amount      REAL,               -- 成交额
    PRIMARY KEY (ts_code, trade_date)
);

-- 最新一期财报关键字段
CREATE TABLE financials (
    ts_code     TEXT,
    period      TEXT,               -- 报告期，如 20241231
    revenue     REAL,               -- 营业收入
    net_profit  REAL,               -- 归母净利润
    roe         REAL,               -- 净资产收益率
    gross_margin REAL,              -- 毛利率
    PRIMARY KEY (ts_code, period)
);

-- AI 含量评分
CREATE TABLE ai_score (
    ts_code     TEXT PRIMARY KEY,
    score       INTEGER,            -- 0-100
    layer       TEXT,               -- 产业链层级
    detail      TEXT,               -- 分项明细(JSON 字符串)
    scored_at   TEXT
);
```

---

## 5. AI 产业链分层框架

五层划分，每层给出建议跟踪的公司类型（类型描述，非荐股）：

| 层级 | 定义 | 建议跟踪的公司类型 |
|---|---|---|
| **算力层** | GPU/ASIC/AI 芯片、芯片设计/IP | AI 芯片设计公司（寒武纪、海光信息、景嘉微、龙芯中科等同类） |
| **模型层** | 基础大模型、垂直行业模型、AI 平台 | 拥有自研大模型或 AI 平台的公司（科大讯飞、三六零、昆仑万维、商汤等同类） |
| **应用层** | AI+金融、医疗、办公、自动驾驶、机器人 | AI 应用落地公司（金融 IT、医疗 IT、办公软件、智能驾驶、机器人本体等） |
| **数据层** | 训练数据、数据标注、语料 | 数据服务/标注公司、拥有稀缺行业语料的公司 |
| **基础设施** | IDC、液冷、光模块、服务器 | IDC 运营商、液冷温控、光模块/光器件、AI 服务器代工 |

v0.1 每层输出：公司清单 + AI 业务占比（依据主营描述/概念标签推断）+ 关键财务指标（营收、净利、ROE、毛利率）。

---

## 6. AI 含量评分维度

评分引擎输出 0–100 的「AI 含量分」，规则 + 关键词打分，**可解释、可追溯**（每分项留痕）。

| 维度 | 权重 | 依据字段 | 打分方式 |
|---|---|---|---|
| AI 概念归属 | 30% | `stock_concept.concept` | 命中 AI 核心概念（人工智能/AIGC/算力/大模型/光模块等）计分，命中越多越高 |
| 主营描述关键词 | 35% | `stocks` 主营/经营范围描述 | 关键词库（AI/人工智能/大模型/芯片/GPU/算力/数据中心/机器人等）命中计数 |
| 产业链层级 | 20% | 五层归属 | 算力层/模型层权重高于应用/基础设施层 |
| 公告/新闻线索 | 15% | 公告标题/摘要（巨潮或 Tushare 公告接口） | 含 AI/算力/大模型关键词的近期公告加分 |

**打分规则要点**：
- 关键词库分层维护（核心词 vs 边缘词），核心词命中权重更高；
- 归一化到 0–100，输出 `detail` JSON 记录各分项原始得分，便于人工复核与调参；
- 评分仅作**研究分类参考**，不构成投资建议，报告中必须明示。

---

## 7. 风险清单与缓解措施

| 风险 | 影响 | 缓解措施 |
|---|---|---|
| Tushare 限流（普通用户 ~200 次/分钟） | 采集中断、被封 | 请求间 sleep、指数退避重试、分批拉取、失败落日志；AkShare 兜底 |
| Tushare 付费/积分门槛 | 部分接口无权限 | 字段降级方案：无权限接口用 AkShare 替代或标注缺失 |
| 字段缺失/口径不一 | 财报对齐错误 | 统一报告期口径、空值显式标注为 NaN、不静默填充 |
| AkShare 接口不稳定 | 备选源不可靠 | 仅作兜底，结果做 schema 校验，失败回退到已有库数据 |
| 合规红线（荐股/目标价/必涨） | 法律风险 | 报告层强制加免责声明；措辞由 compliance-officer 审查；禁"推荐买入/目标价" |
| 评分主观性 | 结论偏差 | 关键词库与权重可配置，分项明细留痕，人工复核 |
| Token 泄漏 | 凭证泄露 | 仅 `os.environ.get("TUSHARE_TOKEN")` 读取，`.env` gitignore，绝不硬编码 |
| 数据时效性 | 报告过期 | 报告文件名带日期，记录数据截止日，每次运行拉取最新快照 |

---

## 8. 关键技术决策（ADR）

### ADR-001：v0.1 采用 SQLite 而非 PostgreSQL
- **Context**：v0.1 仅 50–100 家公司、单机批处理，无并发写入需求。
- **Decision**：使用 SQLite（stdlib `sqlite3`）。
- **Consequences**：零部署、版本可控；多写并发弱、扩展受限，v0.5+ 数据量增大或需并发时再评估 PostgreSQL/DuckDB。

### ADR-002：数据源 Tushare 为主、AkShare 为备
- **Context**：Tushare 字段全、稳定，但付费限流；AkShare 免费但接口不稳定。
- **Decision**：主源 Tushare，接口失败或无权限时 AkShare 兜底，且所有函数 docstring 标注数据来源。
- **Consequences**：需维护双源 schema 适配层；AkShare 仅作降级，不作为评分主依据。

### ADR-003：评分引擎用「规则 + 关键词」而非 LLM
- **Context**：v0.1 需可解释、可复现的 AI 含量分。
- **Decision**：采用规则 + 关键词打分，权重与词库可配置。
- **Consequences**：透明度高、成本低；对语义理解有限，v0.5+ 可引入 LLM 辅助但需保留规则兜底。

### ADR-004：管道串行执行，阶段可单独重跑
- **Context**：批处理场景，失败需定位。
- **Decision**：每阶段独立 CLI 子命令，中间产物入库可断点续跑。
- **Consequences**：调试友好、可重跑；暂不支持增量并行，性能非 v0.1 瓶颈。

---

## 9. 演进路线

### v0.1（本阶段）
数据采集 → SQLite 存储 → AI 含量评分 → Markdown 报告 + 免责声明。

### v0.5
- 历史行情与多期财报，形成时间序列；
- AI 业务占比估算与财务指标趋势对比；
- AkShare 数据源自动降级与 schema 校验；
- 报告增加图表（matplotlib/plotly）、数据来源清单明细；
- 评分引擎增加 LLM 辅助（规则兜底）。

### v1.0
- 增量更新与断点续传、定时任务；
- PostgreSQL/DuckDB 迁移评估；
- 更细粒度的产业链细分与同业对比；
- 合规审查自动化（compliance-officer 接入 CI）。

---

## 附：v0.1 交付物清单（供 worker/data-engineer 实现）

- `requirements.txt`（pandas、tushare、akshare、requests、python-dotenv、pytest）
- `src/config.py` / `src/cli.py`
- `src/data/`（fetcher / cleaner / storage）
- `src/industry/`（chain / scoring）
- `src/report/`（generator）
- `tests/`（评分逻辑单测、清洗单测）
- `reports/ai-stocks-<date>.md`（含免责声明）

> **合规声明**：本方案及后续产出仅供内部研究学习，不构成任何投资建议。所有数据来源于公开渠道（Tushare Pro、AkShare、巨潮资讯网等）。历史数据与评分结果不代表未来表现。
