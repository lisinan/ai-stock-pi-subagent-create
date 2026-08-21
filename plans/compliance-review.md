我已通读所有必要文件。现在输出合规审查报告。

```markdown
# 合规审查 — v0.1

## 总评（1-10）

**8/10 — A 股合规底线全部守住，但「非 AI 股进 AI 报告」「停牌股未过滤」两处需要在 v0.5 前补一下。**

---

## 通过项

### A. 报告层（重点审查 — `src/report/generator.py`）

- [x] **4 段免责声明齐全**（`generator.py:26-30`）
1. `**本报告不构成投资建议。** 内容仅为基于公开数据的程序化整理与评分...`
  2. `**历史数据与评分结果不代表未来表现。** 评分仅供研究分类参考，得分高不代表投资价值高。`
  3. `**投资有风险，入市需谨慎。** ...`
  4. `**本报告由程序自动生成，作者不对其准确性、完整性、及时性承担责任。**`
- [x] **数据来源清单作为正文一部分**（`generator.py:22-24, 65-69`，在「## 数据来源」标题下；不是脚注、不是 README）
- [x] **标题用「研究观察清单」**（`generator.py:47`：`# A 股 AI 产业链研究观察清单`），且 `tests/test_generator.py::test_report_title_is_observation_not_recommendation` 自动校验标题段不含「推荐」
- [x] **公司清单按得分降序 + 「得分高不代表投资价值高」提示**（`generator.py:75-76`）
- [x] **报告头部元数据**：报告日期 + 词库版本 + 评分公司数 + 数据快照（`generator.py:50-56`），符合 ADR-006 可复现性
- [x] **`tests/test_generator.py`** 7 项测试覆盖：数据来源、4 段免责、标题、排序、空数据、keyword_version、文件名

### B. 评分输出措辞（`src/industry/scoring.py`）

- [x] **零敏感词**：全代码 grep `推荐|买入|卖出|目标价|必涨|抄底|逃顶|妖股|牛股|黑马|投资价值|预期收益|年化收益` 无输出
- [x] **输出仅为 0-100 整数 + JSON 明细**，不含买卖评级
- [x] **字段命名中立**：`ts_code / score / layer / detail / keyword_version / snapshot_date / scored_at`（`scoring.py:127-131`）
- [x] **限定语**：「评分仅供研究分类参考」出现在架构文档与免责声明中
- [x] **可复现性**：`test_score_stock_reproducibility` 锁定「同输入同输出」

### C. 数据使用合规

- [x] **不爬取未授权网站**：仅调用官方 Tushare SDK（`fetcher.py:54-56`，`ts.pro_api(token)`），无 `requests.get(网页)` / `scrape` / `crawl` 任何字眼
- [x] **token 仅从环境变量读**：`config.py:50` `os.environ.get("TUSHARE_TOKEN")`，且 `tests/test_config.py::test_config_has_no_token_when_env_unset` 锁定
- [x] **`.env` 在 `.gitignore`**：`.gitignore:2` 列出 `.env`
- [x] **数据来源标注**：报告 `## 数据来源` 段落列明「Tushare Pro（https://tushare.pro）」+ 概念来源（`generator.py:22-24`）
- [x] **`.env.example` 不含真实 token**（仅占位 `your_tushare_token_here`）

### D. 关键词库合规（`src/industry/keywords.yaml`）

- [x] **版本化**：`version: 1.0.0` + `updated_at: 2024-12-01`，并通过 SHA256 哈希写入 `ai_score.keyword_version`（`scoring.py:60-64, 137`）
- [x] **仅用于 AI 概念分类**（`ai_core_concepts` / `ai_peripheral_concepts`），未用于推断「投资价值」
- [x] **零违规词**：grep `妖股|牛股|黑马|必涨|抄底|逃顶` 无输出
- [x] **核心词合规**：23 个核心词（人工智能 / AIGC / 大模型 / GPU / 算力 / 光模块 / 机器人 / 智能驾驶 / 多模态 等）+ 9 个边缘词（云计算 / 金融科技 等），均中性术语

### E. A 股特殊场景（部分通过，见下方条件项）

- [x] **空数据保护**：`generator.py:80-82` 处理 `score_df.empty`，输出 `_（无评分数据，请先运行 ...）_` 不渲染误导性文案（`test_report_empty_score_handled` 锁定）
- [x] **不出现特定股票代码的投资建议**：报告统一用「公司清单 + 得分」形式，无任何 `ts_code` 配「买入/持有」描述
- [△] **停牌公司处理**（部分 — 见条件通过 #2）

---

## 强制打回（必须修复才能用）

无。**v0.1 可发布（带以下两条条件改进项）。**

---

## 条件通过（建议改进，不阻塞发布但建议在 v0.5 前补齐）

### 1.【中】报告未过滤非 AI 股，0 分股会与 AI 股同表呈现

- **位置**：`src/industry/scoring.py:124` `for ts_code in stocks_df["ts_code"]:` + `src/cli.py:84-91` `cmd_score` 流程
- **现状**：v0.1 给所有 `is_active=1` 的股票（约 5000+）全部打分；非 AI 股（如贵州茅台、宁德时代、招商银行）会出现在 `ai_score` 表中，分数为 0，`layer=未分类`。
- **风险**：报告标题为「AI 产业链研究观察清单」，但 0 分非 AI 股被混入「公司清单」表格（`generator.py:82-91`），可能被读者误解为「这些股票也是 AI 候选」。
- **缓解（已存在部分）**：
  - `generator.py:91` 表格里有「未分类」列显示  - `generator.py:97-98` 「按产业链层级分组」小节有「**未分类**：N 家」明确区分
- **最小修复建议**（v0.5 必做）：
  - 在 `cmd_score` 加一行过滤：`stocks_with_concepts = stocks[stocks["ts_code"].isin(concepts["ts_code"].unique())]`
  - 或在 `generator.py` 渲染时，过滤 `score_df[score_df["score"] > 0]` 再排序
  - 推荐：报告里单独加一行说明「本次共纳入 N 家 AI 概念股；另有 M 家为 0 分未纳入清单」

### 2.【中】停牌股未单独过滤

- **位置**：`src/data/fetcher.py:90` `fetch_stock_basic(list_status="L")` + `src/data/storage.py:147-149` `read_active_stocks`
- **现状**：Tushare `list_status='L'` 表示「仍在市」，但**包含停牌股**（停牌 ≠ 退市）。停牌股的 `daily_quote` 当日无数据、`financials` 可能缺失。本版 v0.1评分不依赖行情/财报，所以功能上无 bug。
- **风险**：合规层面，停牌股出现在「研究观察清单」里，读者无法判断其当下是否可交易，**有误导风险**（不是荐股，但容易引发「我现在能买吗」的错误决策）。
- **最小修复建议**：
  - v0.1 报告渲染时，在公司清单表格后加一行脚注：「清单中的部分公司可能处于停牌状态，停牌期间不可交易」
  - 或在 v0.5 接 `daily_quote` 时，过滤「最近 5 个交易日无成交」的标的### 3.【低】`storage.py:156` 残留 `datetime.utcnow()`

- **位置**：`src/data/storage.py:156` `df["snapshot_date"] = datetime.utcnow().strftime("%Y%m%d")`
- **现状**：`scoring.py:120` 与 `cli.py` 等已用 `datetime.now(timezone.utc)`，唯独此处残留 `datetime.utcnow()`（Python 3.12+ 弃用）。
- **风险**：非合规问题，是技术债，但若用户用 Python 3.12+ 跑会出现 DeprecationWarning。
- **最小修复**：`datetime.utcnow()` → `datetime.now(timezone.utc).strftime("%Y%m%d")`

### 4.【低】数据来源声明可更明确

- **位置**：`generator.py:22-24` `DATA_SOURCES`
- **现状**：仅列「Tushare Pro + 概念分类」，未列 AkShare / 巨潮（也未实际使用）。
- **风险**：无。A 股场景下，Tushare ToS 通常要求注明来源（项目 README 第 81 行有写，但报告里可再简短提一句「数据来源：Tushare Pro」）。
- **建议**：在 `generator.py:53` 报告头部元数据后增加一行 `> 数据来源：Tushare Pro（仅供个人研究使用）`。

---

## 风险提示

1. **Tushare ToS 二级传播风险**：Tushare 个人用户协议通常要求「不得对外分发」「不得用于商业用途」「需注明来源」。当前报告若被分享给第三方，存在违反 ToS 的可能。建议 README 与报告头部均明示「仅供个人研究学习，不得对外分发」。
2. **评分「客观性」错觉**：报告按 AI 含量分降序排列，前几名会被读者「下意识」理解为「值得关注的」标的。即便有免责声明，A 股语境下仍存在被监管认定为「变相荐股」的风险。建议在 README 与报告里再加一句「本排序仅基于关键词命中频次，不代表任何投资价值判断」。
3. **未审计代码路径**：v0.1 端到端是 mock 数据验证（`worker-handoff.md:67-75`），真实 Tushare 数据下的行为未经审计。真实数据若出现字段缺失、字段类型异常，可能触发新的合规/技术问题。
4. **AkShare 备源尚未实现**：fetcher.py 未封装 AkShare 调用（`worker-handoff.md:78-79`），Tushare 失败时无降级路径，v0.1 实际是「单源」架构。
5. **关键词库手工维护风险**：`keywords.yaml` 没有 PR/审查流程（`worker-handoff.md:126-129` 仅指明路径），若被恶改（加入「抄底/必涨」类词），评分引擎会沉默接受。建议加 Git hooks 或 CI 校验关键词白名单。

---

## 一句话给用户

**v0.1 可发布（带 2 条条件改进）**，关键问题：
1. ✅ 4 段免责声明 + 数据来源清单 + 「研究观察清单」标题 + 评分排序合规底线全部到位；
2. ⚠️ 「非 AI 股进清单」「停牌股未过滤」是 A 股场景下的次级合规风险，建议 v0.5 之前补上过滤逻辑；
3. 🛡️ 严禁对外分发（仅个人研究），且 README/报告需持续注明 Tushare 数据来源。
```

---