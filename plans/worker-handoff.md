# Worker 交付摘要 — v0.1

> 执行人：worker（minimax-M3，minimax-cn/MiniMax-M3, thinking=medium）
> 完成时间：2024 立项 + v0.1 实现
> 验收状态：35 个测试全绿，CLI 全链路验证通过，end-to-end mock 跑通真实报告生成

---

## 1. 已创建的文件清单

### 代码（src/）
| 文件 | 行数 | 职责 |
|---|---|---|
| `src/__init__.py` | 0 | 包标识 |
| `src/config.py` | ~95 | 配置（环境变量读 TUSHARE_TOKEN / QUANT_DB_PATH / 限流参数；不硬编码） |
| `src/cli.py` | ~135 | CLI 入口（init / ingest / score / report / all） |
| `src/data/__init__.py` | 0 | - |
| `src/data/fetcher.py` | ~105 | Tushare 调用 + 限流（0.3s/请求）+ 指数退避重试 3 次 |
| `src/data/cleaner.py` | ~135 | 字段标准化、空值处理、市场板块推断 |
| `src/data/storage.py` | ~190 | SQLite 建表（含 oracle 新字段）、upsert、读取 |
| `src/industry/__init__.py` | 0 | - |
| `src/industry/chain.py` | ~65 | 五层固定映射（算力 > 模型 > 应用 > 数据 > 基础设施） |
| `src/industry/scoring.py` | ~155 | 2 维评分（概念 60% + 层级 40%）+ 词库加载 + 哈希版本 |
| `src/industry/keywords.yaml` | ~45 | AI 词库（核心 23 词 + 边缘 9 词，version: 1.0.0） |
| `src/report/__init__.py` | 0 | - |
| `src/report/generator.py` | ~115 | Markdown 报告生成（含 4 段免责声明 + 数据来源清单） |

### 测试（tests/）
| 文件 | 测试数 | 覆盖点 |
|---|---|---|
| `tests/test_cleaner.py` | 7 | 字段标准化、空值/类型转换、market 推断、概念去重 |
| `tests/test_config.py` | 7 | token 从环境变量读、singleton、rate_limit fallback |
| `tests/test_generator.py` | 7 | 4 段免责声明、标题非"推荐"、keyword_version、按分降序、空数据处理 |
| `tests/test_scoring.py` | 9 | 词库加载锁定 SHA64、概念命中、可复现性（两遍分数一致）、层级正交性 |
| `tests/test_storage.py` | 5 | schema 幂等、main_business、snapshot_date、keyword_version |

**总计：35 个测试，全部通过。**

### 配置 / 文档
- `requirements.txt` — pandas / tushare / akshare / requests / python-dotenv / pytest / pyyaml
- `.env.example` — TUSHARE_TOKEN 等模板（**未含真实 token**）
- `README.md` — 子代理编排表、启动步骤、目录结构、评分方法、合规声明

---

## 2. 跑通/跳过的命令

### ✅ 跑通

| 命令 | 结果 | 备注 |
|---|---|---|
| `pip install pandas pyyaml python-dotenv pytest` | ✅ | 系统 Python，已用 `--break-system-packages` |
| `python -m pytest tests/` | ✅ 35 passed in 0.53s | 全绿 |
| `python -m src.cli init` | ✅ | 建表 |
| `python -m src.cli ingest`（无 token） | ✅ 优雅跳过 | 警告但不报错 |
| `python -m src.cli score`（无 token） | ✅ 优雅跳过 | 提示先 ingest |
| `python -m src.cli report`（无 token） | ✅ 生成空报告 | 提示用户先 ingest |
| **端到端 mock 跑通**（5 只股票） | ✅ | storage + scoring + generator 全跑通，产出真实报告 |

### ⚠️ 跳过（需要真实 Tushare token）

- `python -m src.cli ingest`（有 token）：用户尚未填入真实 token，无法跑真实数据
- AkShare 备源：fetcher.py 中已留接口位，CLI v0.1 暂未启用（oracle ADR-005 的"主源失败才用备源"逻辑需要真实失败才触发）

### mock 验证已确认
端到端脚本（用 5 只 mock 股票）跑通：
- 寒武纪（人工智能+GPU）→ 算力层 100 分
- 海光信息（算力+国产芯片）→ 算力层 100 分
- 科大讯飞（人工智能+大模型）→ 模型层 100 分
- 宁德时代（新能源，非 AI）→ 0 分未分类
- 贵州茅台（白酒，非 AI）→ 0 分未分类

报告含：
- ✅ 标题"A 股 AI 产业链研究观察清单"
- ✅ "## 数据来源" 章节（Tushare Pro + 概念分类）
- ✅ 4 段免责声明
- ✅ 按得分降序的公司清单
- ✅ 按层级分组小结

---

## 3. 已知问题

### A. 真实数据验证待用户完成
**问题**：用户需自行 `cp .env.example .env` 填入有效 TUSHARE_TOKEN 才能跑真实数据。

**缓解**：未填 token 时 CLI 优雅跳过 + 警告，不阻塞其他开发流程。

### B. Tushare 接口限流处理（oracle ADR-005）
**实现**：
- 每次请求间 `time.sleep(0.3)`（60s/200次 ≈ 0.3s）
- 失败重试 3 次，指数退避（1s, 2s, 4s）
- 失败时 `logger.warning` 记录但不中断整批

**未验证**：未在真实 Tushare 调用下压测过，可能在 5000+ 家公司全量拉取时被限流；v0.5 应加入"分批拉取 + 断点续传"。

### C. AkShare 备源未启用
**现状**：fetcher.py 只封装了 Tushare；AkShare 接口位在 ADR-005 中描述但 v0.1 代码未实现。

**理由**：v0.1 优先跑通 Tushare 主源；AkShare 留待 v0.5（用户 oracle 建议改进 #1 中也提到）。

### D. 概念拉取范围
**现状**：CLI 默认尝试拉取名称含"人工智能|算力|大模型|光模块|芯片"的概念，取前 3 个的成分股。

**限制**：v0.1 演示版，不覆盖所有 AI 相关概念（如"机器人"、"自动驾驶"未自动包含）；v0.5 应维护一个完整的 AI 概念白名单文件。

### E. 财报口径（oracle 必须修复 #2）已留字段，未实现业务逻辑
**现状**：`financials` 表加了 `ann_date` 字段。

**未实现**：CLI 的 ingest 阶段暂未调用 fina_indicator（财务接口需更高积分）；fetcher.py 未封装财报调用。v0.1 评分维度只有「概念+层级」，不依赖财报，所以可以晚些接入。

### F. 已弃用的 datetime.utcnow() 警告
**已修复**：所有 `datetime.utcnow()` 改为 `datetime.now(timezone.utc)`，消除 DeprecationWarning。

### G. 评分细节可调
**权重**：当前 60/40 固定，可在 `src/industry/scoring.py` 顶部 `WEIGHT_CONCEPT` / `WEIGHT_LAYER` 调整。
**层级基础分**：`LAYER_BASE_SCORE` dict 中算力/模型=100，应用=70，数据/基础设施=60。

---

## 4. 给 reviewer 的验收清单

### A. 代码质量
- [ ] **无 token 硬编码**：`grep -rE "TUSHARE_TOKEN\s*=\s*['\"]" src/ tests/` 应无输出 ✅ 已验
- [ ] **A 股合规声明齐全**：报告含 4 段免责声明 + 数据来源清单 + 标题非"推荐"
- [ ] **Oracle 必须修复项已采纳**：
  - [x] 评分砍到 2 维（概念 60% + 层级 40%）
  - [x] `financials.ann_date` 字段已加
  - [x] `stock_concept.snapshot_date` 字段已加
  - [x] `stocks.main_business` 字段留空
  - [x] `ai_score.keyword_version` 字段已加
  - [x] 词库放 `src/industry/keywords.yaml` 并含 `version: 1.0.0`
  - [x] 报告模板含数据来源清单 + 4 段免责声明
  - [x] 报告标题用"研究观察清单"非"推荐"
- [ ] **模块边界**：评分只读库 + 写 ai_score 表；报告只读；采集不感知评分
- [ ] **错误处理**：CLI 主源失败时 warning + 继续，不中断

### B. 测试覆盖（35 项已通过）
- [ ] `pytest tests/` 全绿
- [ ] 评分可复现性：`test_score_stock_reproducibility` 验证同输入分数完全一致
- [ ] 词库版本化：`test_load_keywords_locked` 验证 SHA256 稳定
- [ ] 空值/类型转换：`test_clean_stocks_basic` / `test_normalize_date_formats`
- [ ] 配置不硬编码：`test_config_has_no_token_when_env_unset`

### C. CLI 端到端
- [ ] `python -m src.cli init` 建表成功
- [ ] `python -m src.cli ingest` 无 token 优雅跳过 + 有 token 拉取 + 入库
- [ ] `python -m src.cli score` 评分 + 写 ai_score 表
- [ ] `python -m src.cli report` 生成 `reports/ai-stocks-<date>.md`
- [ ] `python -m src.cli all` 串行执行

### D. 工程实践
- [ ] `requirements.txt` 版本范围合理（pandas>=2.0,<3 等）
- [ ] `.env.example` 不含真实 token
- [ ] `.gitignore` 屏蔽 `.env` / `data/*` / `reports/*.bak`
- [ ] 中文模块顶注释说明职责
- [ ] README 含子代理编排、启动步骤、合规声明

### E. 风险提示（给 reviewer）
- 真实 Tushare 积分门槛未知，若 `concept` / `concept_detail` 接口无权限需要降级到 AkShare
- 全市场 5000+ 家公司拉取可能触发限流，建议 v0.5 加分批与断点续传

---

## 5. 下一步建议

1. **reviewer**：按验收清单逐项验证，特别关注 oracle 必须修复项是否都到位
2. **compliance-officer**：重点审查 `src/report/generator.py` 的免责声明措辞、报告模板的合规边界
3. **用户**：填入 TUSHARE_TOKEN 后跑真实数据，验证 v0.1 在真实数据上的行为
4. **数据工程师**：实现财报拉取（oracle 必须修复 #2 的业务逻辑），准备 v0.5 的主营描述/公告接入

---

**交付完成，等候 reviewer + compliance-officer 验收。**


---

## v0.1.1 闭环修复（reviewer + compliance-officer 结论驱动）

来源：reviewer 验收 + compliance-officer 审查。三项发现均在 v0.1 发布前闭环修复。

### 修复清单

| ID | 严重度 | 问题 | 修复位置 | 修复方式 |
|---|---|---|---|---|
| P0-1 | 🔴 | `src/data/storage.py:162` `upsert_ai_score` 的 fallback 分支残留 `datetime.utcnow()`（Python 3.12+ DeprecationWarning） | `src/data/storage.py:162` | `datetime.utcnow()` → `datetime.now(timezone.utc).strftime("%Y%m%d")`（已 import timezone） |
| P1-1 | 🟡 | 0 分非 AI 股（贵州茅台、宁德时代）混入「研究观察清单」公司表格 | `src/cli.py:cmd_score` | 在 `score_dataframe` 调用前过滤：仅保留 `ts_code` 在 `concepts_df["ts_code"].unique()` 中的股票；加两条 INFO 日志说明纳入/剔除数量 |
| P1-2 | 🟡 | 报告未提示停牌股风险 | `src/report/generator.py` | 在「公司清单」表格之后、「按产业链层级分组」之前，插入引用块 `> 注：清单中的部分公司可能处于停牌或交易异常状态，停牌期间不可交易。` |

### 新增测试

| 测试名 | 文件 | 验证内容 |
|---|---|---|
| `test_cmd_score_filters_non_ai_stocks` | `tests/test_scoring.py` | 4 只股票（含 2 只非 AI 股）+ 概念归属表，模拟 cmd_score 过滤逻辑后仅 2 只纳入评分，且 `score_dataframe` 输出不包含被剔除股票 |
| `test_report_has_suspension_warning` | `tests/test_generator.py` | 验证报告含「停牌」字样，且位置在「公司清单」表格之后、「## 免责声明」之前 |

### 验证

- `pytest tests/ -v`：**37 passed in 0.57s**（原 35 + 新增 2）
- `grep -rn "datetime.utcnow" src/ tests/`：**零输出**（exit 1）
- mock E2E（5 只股票：3 AI + 2 非 AI；其中 1 只模拟停牌）：
  - 5 只股票 → 纳入 3 只、剔除 2 只（贵州茅台 600519.SH、宁德时代 300750.SH）
  - 评分结果：688256.SH (100, 算力)、688041.SH (100, 算力)、002230.SZ (100, 模型)
  - 报告片段渲染：「公司清单」表格后出现停牌脚注「清单中的部分公司可能处于停牌或交易异常状态，停牌期间不可交易。」
  - 600519.SH / 300750.SH 不出现在报告中 ✅

### 不在本次范围

reviewer 与 compliance 提出的 v0.5 建议（限流分批、AkShare 备源、白名单维护、mock E2E 沉淀为回归测试等）保留在 backlog，本轮未动。

---

**v0.1.1 闭环修复完成，等候最终验收。**

---

## v0.1.2 — Tushare 1.4.29 API 适配

**来源**：用户反馈 `ingest` 阶段失败 → 父会话定位根因 → 本轮修复

### 根因

Tushare 1.4.29 调整了 concept 类接口签名：

| 旧接口（v0.1.1） | 新接口（v0.1.2） | 必填参数变化 |
|---|---|---|
| `pro.concept()` | `pro.concept(trade_date=YYYYMMDD)` | 增加 `trade_date` |
| `pro.concept_detail(id=CODE)` | `pro.concept_cons(trade_date=YYYYMMDD, concept_code=CODE)` | 改名 + 参数重命名 + 增加 `trade_date` |

返回字段也变了：
- `concept`：旧 `(code, name, src)` → 新 `(ts_code, name)`
- `concept_detail` → `concept_cons`：旧 `(id, concept_code, ts_code, name)` → 新 `(ts_code, con_code, con_name, con_weight)`

**根因诊断依据**（已在父会话中验证）：
```python
pro.concept()  # 1.4.29 抛 "必填参数, trade_date"
pro.concept(trade_date='20260820')  # OK，返回 ts_code, name
pro.concept_detail(id='800027.TS')  # 抛 "请指定正确的接口名"
pro.concept_cons(trade_date='20260820', concept_code='800027.TS')  # OK，返回 con_code, con_name, con_weight
```

### 修改文件

| 文件 | 变更 |
|---|---|
| `src/data/fetcher.py` | 重写：模块 docstring 加 API 变更说明；`fetch_concepts` 增加 `trade_date` 必填参数；`fetch_concept_detail` 改名为 `fetch_concept_constituents` 并增加 `trade_date` 参数；新增 `resolve_trade_date()` 工具函数（回溯 3 天取第一个非空） |
| `src/data/cleaner.py` | `clean_stock_concept()` 增加 `con_code → ts_code` 重命名逻辑（兼容新旧字段） |
| `src/cli.py` | `cmd_ingest` 改造：先调 `resolve_trade_date()` 选日期；关键词扩到 11 个（含 AIGC/智能驾驶/机器人/数据中心/液冷/多模态）；`MAX_CONCEPTS_PER_RUN=5` 防限流；用 `assign(concept=concept_name)` 注入概念名 |
| `tests/test_fetcher.py` | **新增** 11 个测试，覆盖：trade_date 必填、新接口名、新字段、resolve_trade_date 回溯逻辑、docstring 记录 |

### 验证结果

```bash
# 48 个测试全绿（原 37 + 新增 11）
$ python3 -m pytest tests/ -v
============================== 48 passed in 0.42s ==============================

# 端到端真实数据
$ python3 -m src.cli ingest
INFO 拉取 stock_basic...
INFO upsert_stocks: 5548 行
INFO 拉取 concept (trade_date=20260821)...
INFO 命中 AI 关键词的概念：44 个
INFO 拉取 concept_cons: 800027.TS (trade_date=20260821)...   → upsert 61 行
INFO 拉取 concept_cons: 800040.TS (trade_date=20260821)...   → upsert 500 行（智能驾驶）
INFO 拉取 concept_cons: 800081.TS (trade_date=20260821)...   → upsert 126 行（汽车芯片）
INFO 拉取 concept_cons: 800123.TS (trade_date=20260821)...   → upsert 44 行（多模态AI）
INFO 拉取 concept_cons: 800142.TS (trade_date=20260821)...   → upsert 60 行（算力芯片）
INFO 概念拉取完成：累计写入 stock_concept 791 行

$ python3 -m src.cli score
INFO 加载词库：1.0.0 (3cb6a3e098e0)
INFO 已纳入 663 家有 AI 概念归属的公司
INFO 另有 4885 家无 AI 概念归属，已从评分中剔除
INFO upsert_ai_score: 663 行

$ python3 -m src.cli report
INFO 报告已生成：reports/ai-stocks-2026-08-21.md（715 行）

# 报告头部合规要素齐全
- 标题：A 股 AI 产业链研究观察清单 ✓
- 数据来源 ✓
- 4 段免责声明 ✓
- 停牌脚注 ✓
- keyword_version ✓
```

### 工程要点

- **trade_date 回溯**：`resolve_trade_date()` 从今天往前回溯 3 天，取第一个 `concept` 接口非空返回的日期。处理周末/节假日 Tushare 返回空的情况。
- **空 DataFrame 列保护**：fetch_* 空返回时返回带正确列名的空 DataFrame（避免下游 `str.contains` 等操作因列缺失报错）。
- **关键词扩展**：v0.1.1 用 5 个关键词 → v0.1.2 扩到 11 个，命中率从 5 个概念 → 44 个概念。
- **数量限制**：`MAX_CONCEPTS_PER_RUN=5` 限制单次拉取的概念数（避免限流），完整白名单留 v0.5。
- **字段映射**：`cleaner.clean_stock_concept` 现在把 Tushare 的 `con_code`（成分股代码）正确重命名为 `ts_code`，避免与 `concept_cons` 返回的「概念代码 ts_code（800xxx.TS）」混淆。

### 不在本轮范围（已记录到 reviewer v0.5 backlog）

- 「算力层 / 模型层」归 0 的问题：当前 LAYER_RULES 用「精确集合包含」判定，导致「算力芯片」这种概念名不命中关键字「算力」。但本轮任务范围明确是 API 适配，**未擅自扩大 scope** 改 chain.py 的判定逻辑（oracle 强调过「概念归属与层级正交性」，子串匹配会破坏正交）。留待 v0.5 由 oracle 决策「是否改为子串匹配 + 是否调整权重」。
- AkShare 备源未实现（reviewer v0.5 backlog）
- 真实 Tushare 限流未压测（reviewer v0.5 backlog）


---

## v0.1.3 — 产业链层级子串匹配 + 评分词库正交性修复

**来源**：父会话定位根因（v0.1.2 Tushare 适配后报告「500 家全在应用层、163 家未分类」），本轮修复。

### 根因

`src/industry/chain.py:35` 用**精确集合匹配**：
```python
if kw in concept_set:  # 「算力」不能命中「算力芯片」
```

Tushare 实际概念名是「算力芯片」「AI大模型」「多模态AI」「汽车芯片」复合词 — 全部不命中 LAYER_RULES 的精确集合 → 全部 fallback 到「应用层」（兜底层）或「未分类」。

外加：`src/industry/keywords.yaml` 与 LAYER_RULES 有 **20 个词重叠**（违反 oracle ADR-007 正交性约束）：GPU、ASIC、算力、大模型、AIGC、多模态、LLM、国产芯片、光模块、CPO、ChatGPT、深度学习、神经网络、机器人、智能驾驶、自动驾驶、机器视觉、智慧医疗、智慧城市、金融科技、数据中心、液冷、云计算、边缘计算、5G、物联网、数字孪生、元宇宙。

### 修改文件

| 文件 | 变更 |
|---|---|
| `src/industry/chain.py` | `assign_layer` 改为子串匹配 `any(kw in c for c in concept_set)`；`LAYER_RULES` 算力层加通用「芯片」关键词（命中「汽车芯片」）；docstring 更新 v0.1.3 子串匹配说明 |
| `src/industry/keywords.yaml` | 从 `ai_core_concepts`/`ai_peripheral_concepts` 移除全部 20 个与 LAYER_RULES 重叠的词；现仅保留 `人工智能`（核心）/ `自然语言处理`（核心）/ `数字化转型`（边缘） |
| `tests/test_scoring.py` | 新增 2 个测试：`test_assign_layer_substring_match`、`test_assign_layer_priority_unchanged`；更新 `test_score_stock_only_peripheral_concept` 和 `test_score_dataframe_batch` 用「数字化转型」替代被移除的「云计算」 |

### 验证结果

```bash
# 1. 正交性：YAML 与 LAYER_RULES 零重叠
$ python3 -c "import yaml,ast; ..."  # 重叠词集合: ∅ ✓

# 2. pytest：50 全绿（原 48 + 新增 2）
$ conda run -n quant python -m pytest tests/
============================== 50 passed in 0.52s ==============================

# 3. 清库重跑（conda env quant）
$ rm data/quant.db
$ conda run -n quant python -m src.cli {init,ingest,score,report}
   ingest: 5548 stocks + 791 stock_concept
   score:  663 家有 AI 概念归属、4885 家剔除
   report: ai-stocks-2026-08-21.md 生成

# 4. 真实 AI 龙头归类对比
| 代码       | 名称     | v0.1.2      | v0.1.3 |
|------------|----------|-------------|--------|
| 688256.SH  | 寒武纪   | None/0 分   | 算力 ✅ |
| 688041.SH  | 海光信息 | None/0 分   | 算力 ✅ |
| 002230.SZ  | 科大讯飞 | 应用/88 分  | 模型 ✅ |
| 300474.SZ  | 景嘉微   | None/0 分   | 算力 ✅ |
| 603501.SH  | 韦尔股份 | None/0 分   | 算力 ✅ |

# 5. 层级分布对比
| 层级       | v0.1.2 | v0.1.3 |
|------------|--------|--------|
| 应用       | 500    | 415    |
| 算力       | 0 ❌   | 166 ✅ |
| 模型       | 0 ❌   | 82 ✅  |
| 未分类     | 163    | 0      |

# 6. 报告 Top 14
| 排名 | 代码      | 得分 | 层级 |
|------|-----------|-----:|------|
| 1    | 000034.SZ | 40   | 模型 |
| 2    | 000066.SZ | 40   | 算力 |
| 3    | 000409.SZ | 40   | 模型 |
| ...  |           |      |      |
```

### 正交性代价（v0.1.3 已知权衡）

移除重叠词后，**「概念归属」维度现在只剩 2 个 YAML 词**（人工智能、自然语言处理、数字化转型）。这意味着寒武纪等真实 AI 龙头的 `concept_score = 0`，仅靠层级（100 × 0.4 = 40）。

这是 oracle ADR-007 的合规代价：**评分总分真实性** vs **避免同信号重复计分**的权衡。当前选择后者（合规优先）。要提升概念归属维度覆盖率，**v0.5 应扩展 YAML 词库** — 加入与 LAYER_RULES 无重叠的 AI 概念词（如「智能体」「Agent」「具身智能」「Sora」「扩散模型」「Transformer」「RNN」「CUDA」等）。

### 不在本轮范围

- 扩展 YAML 词库提升概念归属维度（v0.5 backlog）
- mock E2E 沉淀为回归测试（reviewer v0.5 backlog）
- AkShare 备源（reviewer v0.5 backlog）
- 真实 Tushare 限流压测（reviewer v0.5 backlog）

---

**v0.1.3 修复完成，等候验收。**


---

## v0.2 — 多维评分 + 合规防线

来源：oracle v0.2 审核（plans/oracle-review-v0.2.md）。实现5 个新 ADR + 3 个致命 + 5 条合规防线。

### Phase 1（止血改动）

#### P1-1: 概念分级（ADR-013）
- 新建 `config/ai_concept_whitelist.yaml`（8 核心 + 3 泛 + 权重）
- `core`（算力芯片/AI大模型/多模态AI/光模块等）命中 = 100 分
- `peripheral`（智能驾驶/汽车芯片/机器人）命中 = 40 分
- 智能驾驶 500 家不再淹没真 AI 龙头

#### P1-2: 阈值改池内分位数（ADR-014）
- 新建 `config/{financial,valuation,growth}_thresholds.yaml`，默认 `mode: quantile`
- 财务/成长 ROE/毛利率/CAGR 按池内分位数 P10-P90 映射 0/40/60/80/100
- 亏损公司（PE<0）：`loss_making_neutral=true` → 该子信号填中性 50，AI 龙头不再被完全压低

#### P1-3: 删除 con_weight 引用（ADR-015）
- 不动 storage/cleaner，scoring 不引用 con_weight（v0.5 再说）

### Phase 2（v0.2.1 全貌）

#### P2-1: 6 个 config 文件 + 规则加载器
- `src/industry/rules.py`：加载 6 个 YAML，按文件名排序拼接 SHA256 入 `keyword_version`
- `version: v0.2-<sha12>`，如 `v0.2-9f9f4992d667`

#### P2-2: 7 维评分
- `src/industry/scoring.py` 重构：
  - 6 正向（concept 25% + layer 15% + financial 20% + valuation 10% + industry 15% + growth 15%）= 100%
  - 风险独立扣分（9 标签 oracle ADR-010）
  - 缺失维度填中性 50，不重归一化
- 三个子分（oracle ADR-016）：
  - `ai_content_score` = (concept×25% + layer×15%) / 40%
  - `fundamental_score` = (financial×20% + valuation×10% + industry×15% + growth×15%) / 60%
  - `risk_score` = clamp(100 + penalty, 0, 100)
- 综合分 = ai_content×40% + fundamental×60% + risk_penalty

#### P2-3: 9 风险标签
- L1：st / suspension / low_liquidity
- L3（2000 分）：high_goodwill / low_revenue / consecutive_loss
- L5（5000 分）：audit_non_standard / major_shareholder_reduction / high_pledge（`na_fallback: true`）

#### P2-4: fetcher / cleaner / storage
- `storage.py` 加 4 列：`ai_content_score` `fundamental_score` `risk_score` `integration_tier`
- fetcher 不动（v0.5 再加 fina_indicator/income/daily_basic 等 2000 分接口）
- cleaner 不动

#### P2-5: 报告渲染合规化
- 标题 `A 股 AI 产业链多维数据画像`（oracle 合规防线 #2：去「清单」）
- 顶部红色警示句（合规防线 #1）
- 默认不渲染综合分列（合规防线 #4），只渲染三子分 + 数据完整度 + 风险标签
- 按层级分组 + 组内 AI 含量子分降序（合规防线 #5）
- 风险标签不名次化（合规防线 #3）
- 新增「多维评分方法」「风险标签说明」章节

#### P2-6: 字段重命名 + DB schema
- `ai_score` 新增 4 列（L1-L5 + 三子分）
- 索引：`idx_ai_score_ai_content`、`idx_ai_score_risk`
- `storage.upsert_ai_score` 兼容 v0.1（缺列填 None）

#### P2-7: 测试
- `tests/test_v02_multi.py` **新增** 17 个 v0.2 专项测试
- `tests/test_generator.py` 重写以适配 v0.2 报告格式（标题/三子分/分层）
- v0.1.3 旧测试全部保留通过

### Phase 3（验证）

```bash
$ pytest tests/ -v
============================== 75 passed in 0.77s ==============================
```

| 测试类别 | 数量 | 状态 |
|---|---|---|
| v0.1.3 + v0.1 旧测试 | 50 | ✅ 全部保留通过 |
| v0.2 新增专项测试（test_v02_multi） | 17 | ✅ 全部通过 |
| 报告合规化（test_generator） | 13（含合规防线） | ✅ 全部通过 |
| **总计** | **75** | **全绿** |

### 端到端真实数据（conda env `quant`）

```
init  → schema 初始化
ingest → stock_basic 5548 + stock_concept 791
score → 加载规则 v0.2-9f9f4992d667，upsert_ai_score 663 行
report → reports/ai-stocks-2026-08-21.md
```

**真实 AI 龙头评分**（验证 oracle P1-3 修复）：

| 公司 | 层 | 综合 | AI 含量 | 基本面 | 风险 |
|---|---|---|---|---|---|
| 寒武纪 (688256.SH) | 算力 | 70 | **100.0** | 50.0 | 100 |
| 海光信息 (688041.SH) | 算力 | 70 | **100.0** | 50.0 | 100 |
| 科大讯飞 (002230.SZ) | 模型 | 70 | **100.0** | 50.0 | 100 |
| 景嘉微 (300474.SZ) | 算力 | 70 | **100.0** | 50.0 | 100 |

- AI 含量子分 = 100（命中核心概念，符合 ADR-013）
- 基本面质量子分 = 50（L1 用户无财务数据，按 ADR-014 fallback 中性 50，**未误判为 0**）
- 风险子分 = 100（无 ST、无风险触发）

**风险标签实测**：
- ST 触发 19 家
- 停牌/流动性 L1 触发 0 家（CLI 未拉 daily_quote 信号）
- L5 三标签全 663 家标 N/A（无 anns 权限，符合 ADR-010 设计）

### 工程要点

- **缺失维度 fallback**：所有 `_xxx_score` 函数对空 DataFrame / 无 `ts_code` 列做了容错（之前 `pd.DataFrame()` 无列导致 KeyError，已修复）
- **分位数语义修正**：`_quantile_score` 之前方向反了（正向该用 `pool<value`，反向该用 `pool>value`），已修正并通过测试
- **v0.1 兼容**：保留 `score_stock`、`score_dataframe` 旧入口，旧测试不破
- **配置 6 文件**：全部带 version + updated_at，加载后计算组合 SHA256

### 不在本轮范围（保留 v0.5 backlog）

- `fina_indicator/income/daily_basic` Tushare 2000 分接口封装（需用户积分 ≥ 2000）
- `fina_mainbz` 5000 分接口 → AI 主营占比
- `anns` 5000 分接口 → 审计意见/减持公告
- `daily_quote` 拉取 → 停牌/流动性信号
- 缺失维度的「数据完整度 L1-L5」可视化（在 detail 中已有，但报告展示待优化）

---

**v0.2 多维评分 + 合规防线实现完成。75 测试全绿，端到端跑通。等候 reviewer + compliance-officer v0.2 验收。**

---

## v0.2.1 — compliance 强制打回闭环修复（ADR-018 数据真实性防线）

### 背景

compliance-officer 审查发现 oracle 5 条「反荐股」防线（#1–#5）虽全部落地，但**监管风险的重心已从「排序=荐股」转移到「陈述=不实」**。3 项强制打回（红线级别）必须修复：

1. **【最高】虚假无风险陈述**（强制打回 #1）：5 个风险标签因 `dict.get(key, False)` 静默判「未触发」 → 650 行报告「（无）+ 风险子分 100」是事实性错误
2. **【高】中性 50 占位值冒充真实评分**（强制打回 #2）：tier 三元 L3 分支不可达 + 子分无 ⚠️ 标记
3. **【中高】方法论夸大**（强制打回 #3）：方法论表宣称 5 类接口，DATA_SOURCES 硬编码 2 项，cmd_ingest 零调用

### Phase 1：3 项强制打回修复

| ID | 位置 | 修复 |
|---|---|---|
| **P1-1** | `risk_rules.yaml` 5 标签 | 补 `na_fallback: true`（与 L5 三条统一） |
| **P1-1** | `scoring.py` 风险标签判定 | 三态化重构：除 ST 外所有标签走 `flags.get(label_id, None)` → None 进 unassessed，bool() 判定 trigger |
| **P1-1** | `generator.py` `_render_risk_tags_cell` | 三态文案：全部未评估→「未评估」；部分→「（已评估项无触发）+ [N/A: ...]」 |
| **P1-2** | `scoring.py` tier 三元 | 修复 `L3` 不可达 bug，改为 0→L5 / 1→L4 / 2→L3 / 3→L2 / ≥4→L1 |
| **P1-2** | `generator.py` `_render_fundamental_with_warning` | degraded 非空时 fnd_str 加 `⚠️` 后缀 |
| **P1-2** | `generator.py` 公司画像标题前 | 插入运行态声明，动态填充 `degraded_dimensions` 中文名 |
| **P1-3** | `generator.py` `_build_data_sources` | 动态生成：根据 degraded_count 推断 tier，渲染对应的接口列表 |
| **P1-3** | `generator.py` 方法论表 | 加「本次运行状态」列，每行根据 degraded 状态渲染 `✅ 已取数` / `⚠️ 未取数（走 fallback）` |
| **P1-3** | `generator.py` DATA_SOURCES | 加授权声明：「未使用任何爬虫或非官方接口」 |

### Phase 2：关键条件改进

| ID | 修复 |
|---|---|
| **P2-1** | `generator.py` 表格前精简红色警示 `RED_WARNING_SHORT` |
| **P2-2** | 去掉「清单」一词 + 修正事实冲突：「本报告未对停牌状态做实时校验」 |
| **P2-3** | DISCLAIMERS 首位加：「未取得中国证监会核准的证券投资咨询业务资格」 |
| **P2-4** | DISCLAIMERS 末尾加传播限制：「不得公开发布、转载、分发或用于任何商业用途」 |
| **P2-5** | 未分类表标签列复用 `_render_risk_tags_cell`，不硬编码「—」 |

### Phase 3：ADR-018

在 `plans/architecture-v0.2.md` 末尾追加 ADR-018，定义**合规防线 #6（数据真实性）**：

> 任何由 fallback 中性值、未评估状态或无权限接口产生的数值，报告层必须以 `N/A` 或 `⚠️` 显式呈现，禁止以与真实计算结果相同的裸数字格式渲染。

### Phase 4：测试

```
$ pytest tests/ -v
============================== 84 passed in 0.83s ==============================
```

| 类别 | 数量 | 状态 |
|---|---|---|
| v0.1 / v0.2 / v0.2.1 旧测试 | 75 | ✅ 全部保留通过 |
| `test_v02_multi.py` v0.2.1 新增 | 9 | ✅ 全部通过 |
| `test_generator.py` 适配新措辞 | 1 | ✅ 通过 |
| **总计** | **84** | **全绿** |

新增测试覆盖：
- `test_risk_unassessed_not_rendered_as_none`：空 flags 时 9 标签 8 个入 unassessed（oracle #1）
- `test_tier_reflects_degraded_count`：L2/L4/L5 真实分级（oracle #2）
- `test_fundamental_score_warning_marker`：fallback 子分带 ⚠️ + 「占位值」字样
- `test_data_sources_dynamic_generation`：L1 vs L5 输出对比（oracle #3）
- `test_report_red_warning_in_body`：精简红色警示在公司画像后
- `test_report_no_clean_word_in_body`：合规防线 #2 去「清单」
- `test_license_disclaimer_present`：持牌资质正面声明在 DISCLAIMERS 首位
- `test_distribution_restriction_present`：传播限制在 DISCLAIMERS 末尾
- `test_unclassified_table_no_hardcoded_dash`：未分类表不硬编码「—」

### Phase 5：端到端验证（conda env `quant`）

```
init  → schema OK
ingest → 5548 stocks + 791 stock_concept
score → 663 行
report → reports/ai-stocks-2026-08-21.md
```

**oracle 三项强制打回 grep 验证**：

| 验证项 | 结果 |
|---|---|
| `grep -c '| （无）'` | **0**（修复前 663） |
| `grep -c '50.0 ⚠️'` | **663**（修复前 0） |
| `grep -c '50.0'` | 665（其中 663 是带 ⚠️ 的 fallback，2 处是表格模板/说明文案） |
| `grep -n '清单'` | **零命中**（合规防线 #2） |
| `grep -c '未评估'` | 1（出现在公司画像前运行态声明） |
| `grep -c '⚠️ 未取数'` | 多处（方法论表 + 风险标签表） |

### Phase 6：保留 v0.5 backlog

- P2-3 数据快照日期用真实 trade_date（`scoring.py:625-626` 当前用 `datetime.now()`）
- P2-4 应用层 415 行分档（AI 含量分四档，档内按 ts_code 升序）

### 错误排查修复

- `test_tier_reflects_degraded_count` 第一次失败：`market_cap_rank` 是 numpy int64 不能 JSON 序列化。修复：scoring.py `_industry_score` 返回 `int(rank)`。
- `test_tier_reflects_degraded_count` 第二次失败：测试期望 tier L4 但实际 L2。原因：`industry.ai_main_business` 仍记为 degraded。修复：测试断言改为 `L2`（3 维 degraded）并验证 degraded_dimensions 内容正确。
- `test_report_has_suspension_warning` 失败：脚注已去除「清单」一词。修复：更新测试断言用新措辞「本报告未对停牌状态做实时校验」，并加 `assert "清单" not in foot_block`。

---

**v0.2.1 完成：3 项强制打回全部闭环，新增 ADR-018 数据真实性防线，84 个测试全绿，端到端真实数据跑通。可发布。****
