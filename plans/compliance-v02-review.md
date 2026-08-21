I have all the evidence needed. Here is the complete compliance review artifact.

```markdown
# 合规审查 — v0.2

> 审查人：compliance-officer · 审查日期：2026-08-21 · 审查对象：v0.2 多维评分系统
> 审查范围：`src/report/generator.py`、`src/industry/scoring.py`、`src/cli.py`、`config/risk_rules.yaml`、`config/ai_concept_whitelist.yaml`、`reports/ai-stocks-2026-08-21.md`、`tests/test_generator.py`
> 红线来源：`plans/oracle-review-v0.2.md` 合规审查段（5 条防线）

---

## 总评（1-10）

**7/10** — oracle 的 5 条「反荐股」防线**全部落地且有回归测试锁死**，「排序=变相荐股」这条主要监管暴露面已被有效关闭；但审查中发现一条 oracle 未识别的**新暴露面：报告向读者呈现了未经评估的「无风险 / 基本面 50 分」事实性错误陈述**，属于误导性陈述红线，必须修复后才能使用。

---

## oracle 5 条合规防线判定

| # | 防线 | 通过/打回 | 证据 |
|---|---|---|---|
| 1 | 红色警示句 | **通过**（附条件） | `generator.py:42-45` 定义 `RED_WARNING`，`generator.py:89` 渲染；实际产出 `reports/ai-stocks-2026-08-21.md:8` 含全部三要素：「不代表投资价值排序」+「任何名次都不构成买入/卖出建议」+「仅供内部研究学习」。回归测试 `tests/test_generator.py:76-83` 锁定。**条件项**：oracle 原文要求「报告头部 **+ 排序结果顶部** 各加一条」，当前仅头部 1 处，正文表格（report:59-63）距警示 51 行，见条件通过 #1 |
| 2 | 标题去「清单」 | **通过**（附条件） | `generator.py:79` `# A 股 AI 产业链多维数据画像`；report:1 一致。标题段无「清单/推荐/Top/研究观察清单」。回归测试 `tests/test_generator.py:61-73` 断言 `"推荐" not in header`、`"Top" not in header`、`"研究观察清单" not in header`。**条件项**：正文脚注仍留 1 处「清单」（`generator.py:206` / report:739），见条件通过 #2 |
| 3 | 风险标签不名次化 | **通过** | 全仓 grep `最危险\|风险排名\|风险榜\|Risk Top` = **0 命中**。风险标签仅作为行内第 6 列（`generator.py:161,176`）；`generator.py:208` 显式声明「风险标签仅作为每家公司的附加标签列呈现，**不进行名次化排序**」（report:741）。组内排序键为 `ai_content_score`（`generator.py:158`），**不含** `risk_score`。回归测试 `tests/test_generator.py:124-135` 锁定 |
| 4 | 默认不渲染综合分 | **通过** | 表头 `generator.py:161` / `194`：`代码 \| AI 含量子分 \| 基本面质量子分 \| 风险子分 \| 数据完整度 \| 主要风险标签` — **无综合分列、无名次列**。全报告 grep「综合分」仅 3 处，全部位于方法论说明段（report:33/41），且 report:41 主动声明「报告**默认不渲染「综合分」列**」。`score` 字段仅入 `ai_score` 表，`generator.py` 全文未读取 `row["score"]`。回归测试 `tests/test_generator.py:101-122` 断言表头 `"综合分" not in header_line` |
| 5 | 按层级分组排序 | **通过** | `generator.py:154-158`：`for layer in V02_LAYERS` → `sub_df[score_df["layer"]==layer]` → `sort_values(["ai_content_score","ts_code"], ascending=[False,True])`。**排序键是 AI 含量子分，不是综合分**。实际产出 report:59「## 公司画像（按产业链层级分组，组内按 AI 含量子分降序）」+ 3 个层级小节（算力 166 / 模型 82 / 应用 415 = 663）。回归测试 `tests/test_generator.py:86-98` 锁定 |

**5 条防线判定：5 通过（其中 2 条附非阻塞条件项），0 打回。**

补充说明（措辞差异，属**正确适配**非偏离）：oracle 原文警示句为「下表按程序化多维**评分降序排列**」，实现改为「下表按程序化多维画像**分组呈现**」。因防线 #5 已把「全表按综合分降序」改为「层级分组」，若保留原措辞反而构成对读者的**事实性错误描述**。此处适配正确，不打回。

---

## 通过项

### A. 5 条防线
- [x] 防线 #1 红色警示句存在且三要素齐全（report:8）
- [x] 防线 #2 标题为「多维数据画像」，无荐股暗示词
- [x] 防线 #3 风险标签零名次化（`最危险/风险排名` 0 命中）
- [x] 防线 #4 主表格不渲染综合分、不含名次列
- [x] 防线 #5 层级分组 + 组内 AI 含量子分降序（非综合分）
- [x] **5 条防线均有 pytest 回归测试锁死**（`tests/test_generator.py:61,76,86,101,124`）—— 这是本次审查最重要的加分项：防线不会在下一版被静默改回

### B. 评分系统本身
- [x] **综合分 / 三子分在 detail JSON 完整可见**：`scoring.py:565-585` detail 含 `sub_scores.{ai_content_score, fundamental_score, risk_score}` + `total_raw` + `final`；`score` 列独立入 `ai_score` 表（`scoring.py:597`）。数据层完整，展示层收敛 —— 符合 ADR-016
- [x] **报告不渲染综合分列、不排名次**：见防线 #4
- [x] **AI 含量子分与基本面质量子分同时展示**（`generator.py:161`），机制上防「AI 含量高=好公司」误读
- [x] **风险子分独立成列**（`generator.py:161` 第 4 列），未被折叠进标签，符合 oracle 建议改进 #4
- [x] **4 段免责声明全到位**：`generator.py:34-39` → report:745-748，含「本报告不构成投资建议」「历史数据与评分结果不代表未来表现」「投资有风险，入市需谨慎」「程序自动生成不承担责任」；回归测试 `tests/test_generator.py:50-58` 锁定
- [x] **「AI 含量评分高的公司不代表投资价值高」固定句在报告中**：出现 **2 次** —— report:37（关键合规设计段）+ report:746（免责声明段）
- [x] **数据来源清单在报告中**：report:10-13 「## 数据来源」章节（内容准确性问题另见强制打回 #3）
- [x] **零方向性措辞**：`买入/卖出/目标价/必涨/抄底/逃顶/妖股/牛股/黑马/预期收益/年化收益/推荐/榜单` 在报告正文中**除否定句外零命中**（详见「关键措辞 grep 结果」）

### C. 风险标签
- [x] **9 个标签在 `config/risk_rules.yaml` 完整定义**：`st / suspension / low_liquidity / high_goodwill / low_revenue / consecutive_loss / audit_non_standard / major_shareholder_reduction / high_pledge`，每条均含 `trigger` + `data_source` + `integration_tier` + `points`，全部可审计、可版本化
- [x] **L5 无权限标签（anns / 质押）显式 N/A**：`risk_rules.yaml` 三条标 `na_fallback: true`；`scoring.py:483-501` 走 `unassessed` 分支不扣分；report 每行尾部显示 `[N/A: audit_non_standard, major_shareholder_reduction, high_pledge]`
- [x] **风险只扣不加**：`scoring.py:503` `risk_score = max(0, min(100, 100 + penalty))`，无「无风险加分」通道
- [x] **报告中风险标签仅作行内附加列，不做排名**：见防线 #3

### D. 数据合规
- [x] **无未授权数据源**：全仓 grep `requests / urllib / BeautifulSoup / selenium / akshare / eastmoney / sina / xueqiu` → **0 命中**（唯一 `https://` 命中是 `generator.py:30` 数据来源标注文本）。数据获取全部经 `tushare` 官方 SDK（`fetcher.py:75-80` `ts.pro_api(token)`），token 从 `.env` 读取，符合官方授权路径
- [x] **无诱导绕过风险提示的逻辑**：`generator.py` 中警示句/免责声明为无条件拼接，无任何 flag/参数可关闭

### E. 有利设计（非要求项，值得保留）
- [x] 报告只渲染 `ts_code` 不渲染公司简称 —— 显著降低「名单可直接照单操作」的观感，建议**保持不变**
- [x] `cli.py:139-148` 过滤无 AI 概念归属股票，避免 0 分非 AI 股混入（沿用 v0.1 compliance P1-1）
- [x] `scoring.py:585` detail 内嵌 `rules_manifest`（逐文件 SHA），规则版本可追溯

---

## 强制打回（必须修复才能用）

### 1.【红线·风险揭示不实 / 严重】5 个风险标签无数据却被渲染为「无风险」，构成事实性错误陈述

- **位置**：
  - `src/cli.py:178` — `"flags": {},  # L1 暂只有 st/停牌；其他标签等 ingest 阶段填充`
  - `src/industry/scoring.py:474` — `is_triggered = flags.get("suspension", False)`
  - `src/industry/scoring.py:476` — `is_triggered = flags.get("low_liquidity", False)`
  - `src/industry/scoring.py:478` — `is_triggered = flags.get("high_goodwill", False)`
  - `src/industry/scoring.py:480` — `is_triggered = flags.get("low_revenue", False)`
  - `src/industry/scoring.py:482` — `is_triggered = flags.get("consecutive_loss", False)`
  - 产出后果：`reports/ai-stocks-2026-08-21.md:65-738`，约 **650 行**显示 `| 100 | L1 | （无） [N/A: audit_non_standard, ...] |`
- **原文片段**（report:65）：
  `| 000066.SZ | 100.0 | 50.0 | 100 | L1 | （无） [N/A: audit_non_standard, major_shareholder_reduction, high_pledge] |`
- **风险**：`cli.py:178` 传入空 `flags`，且 `ingest` 全流程（`cli.py:41-124`）**从未采集 `daily_quote / income / balancesheet`**（oracle 实测这两表 0 行）。因此 9 个标签中**只有 `st` 被真实评估过**（基于 `stock_basic.name`），另外 5 个（停牌 / 流动性差 / 高商誉 / 营收<1亿 / 连续亏损）**因 `dict.get(key, False)` 的默认值被静默判为「未触发」**，与 L5 三标签的 `None → unassessed` 分支处理不一致。
  报告因此向读者输出两条错误事实：(a)「主要风险标签：（无）」；(b)「风险子分：100」（满分=最安全）。这直接违反本岗红线 **#7 必须有风险提示** 与 **#3 数据必须可公开溯源**——一个未被检查的项目不能呈现为「已检查且通过」。在 A 股语境下，**声称某公司「无风险标签」比给它排个名次的监管暴露面更大**：前者是可被证伪的事实性陈述，后者尚可用免责声明覆盖。
  尤其危险的组合：report:739 脚注承认「部分公司可能处于停牌或交易异常状态」，而同一份报告的 `suspension` 标签对所有 663 家显示「（无）」—— 报告**自相矛盾**。
- **最小修复建议**：
  1. `scoring.py:472-482` 五处改为与 L5 同构的三态判定：
     `val = flags.get("<id>", None)` → `if val is None: unassessed.append(label_id)` → `else: is_triggered = val`；
  2. `risk_rules.yaml` 为 `suspension / low_liquidity / high_goodwill / low_revenue / consecutive_loss` 五条补 `na_fallback: true`（语义统一为「无数据即 N/A」）；
  3. `generator.py:176` 的 `"（无）"` 改为条件文案：当 `len(unassessed) == 9` 时渲染 `未评估`；当 `0 < len(unassessed) < 9` 时渲染 `（已评估项无触发）`，**禁止在存在未评估项时输出裸「（无）」**；
  4. `generator.py:161` 表头「风险子分」改为「风险子分（已评估项）」，并在表下加注：`风险子分仅基于本次实际取数的 N/9 个标签计算，其余标签标 N/A，不代表该公司无相应风险`；
  5. 新增回归测试 `test_risk_unassessed_not_rendered_as_none`：断言空 `flags` 时 `unassessed` 长度为 9、报告不出现裸「（无）」。

### 2.【红线·误导性陈述 / 高】基本面质量子分全表 50.0 为 fallback 占位值，报告未做任何标记

- **位置**：
  - `src/industry/scoring.py:592` — `tier = "L1" if not degraded else ("L3" if len(degraded) <= 2 else "L1")`
  - `src/report/generator.py:167` — `tier = row.get("integration_tier") or "—"`
  - `src/report/generator.py:171-172` — `fnd_str = f"{fnd:.1f}" ...`（无 ⚠️ 分支）
  - 产出后果：`reports/ai-stocks-2026-08-21.md:65-738` 全部 663 行的「基本面质量子分」= `50.0`、「数据完整度」= `L1`
- **原文片段**（report:65 与 report:730 完全同值）：
  `| 000066.SZ | 100.0 | 50.0 | 100 | L1 | ... |` / `| 920806.BJ | 51.2 | 50.0 | 100 | L1 | ... |`
- **风险**：`cli.py:163-166` 传入三个**空 DataFrame**（`empty_fin / empty_val / empty_growth`）+ `ai_main_business=None`，导致 `financial / valuation / industry / growth` **4 个维度（占正向权重 60%）全部走中性 50 fallback**。`fundamental_score = (0.20×50 + 0.10×50 + 0.15×50 + 0.15×50)/0.60 = 50.0` —— 这是一个**编造的占位数字，被以与真实评分完全相同的格式呈现**。
  更严重的是 `scoring.py:592` 的 tier 三元表达式存在逻辑缺陷：`len(degraded)==0`（数据齐全）与 `len(degraded)==4`（数据全缺）**都返回 `"L1"`**，`"L3"` 分支实际不可达。因此「数据完整度」列在两种极端情况下显示同一个值，**该列当前不承载任何信息**，反而给读者「已达 L1 数据标准」的错误暗示。
  这违反 oracle「必须修复 #4」的明确要求（「报告层必须显式展示数据完整度……不能只靠 detail JSON 里一行小字」），也违反本岗红线 **#6 必须标注数据来源**的实质精神——用占位值冒充计算结果，等同于来源不实。
- **最小修复建议**：
  1. 修 `scoring.py:592` 逻辑：按 `len(degraded)` 分级，如 `0→L5 / 1→L4 / 2→L3 / 3→L2 / ≥4→L1`，并在 detail 中已有的 `fallback.degraded_dimensions` 基础上补 `degraded_count`；
  2. `generator.py:171-172`：当该公司 `degraded_dimensions` 非空时，子分渲染为 `50.0 ⚠️`（或直接 `N/A`）；
  3. `generator.py:147` 章节标题下、表格前插入一行运行态声明：
     `> ⚠️ 本次运行 6 个正向维度中 4 个（财务/估值/行业地位/成长）无数据，相关子分为中性 50 占位值，**不代表真实基本面水平**；「基本面质量子分」列本次不具区分度。`
  4. 新增回归测试：断言当 4 维缺失时报告含「占位值」字样且 `fundamental_score` 带 ⚠️ 标记。

### 3.【红线·数据来源不实 / 中高】方法论表宣称使用 5 类财务接口，本次运行实际零调用；数据来源清单仅 2 项

- **位置**：
  - `src/report/generator.py:29-32` — `DATA_SOURCES` 硬编码 2 项（Tushare 基本信息 + 概念归属）
  - `src/report/generator.py:106-113` — 方法论表硬编码宣称 `fina_indicator` / `daily_basic` / `total_mv` / `fina_mainbz`
  - `src/report/generator.py:130-140` — 风险标签表宣称 `daily_quote` / `income` / `balancesheet` / `anns`
  - 产出后果：`reports/ai-stocks-2026-08-21.md:10-13`（来源清单 2 项）vs `report:20-25`（方法论表宣称 5 类接口）vs `report:47-57`（风险表宣称 4 类数据源）
- **原文片段**（report:22-24）：
  `| 财务质量 | 20% | fina_indicator（ROE/毛利率/净利率/资产负债率/经营现金流，池内分位数） |`
  `| 估值合理性 | 10% | daily_basic（PE_ttm/PB/PEG，亏损公司 loss_making 中性 50） |`
  `| 行业地位 | 15% | daily_basic.total_mv（市值分位）+ fina_mainbz（AI 主营占比） |`
- **风险**：`cli.py:41-124` 的 `cmd_ingest` **只采集 `stock_basic` 与 `concept_cons`**，从未调用 `fina_indicator / daily_basic / income / balancesheet / anns`。报告方法论表把「设计意图」写成了「数据来源事实」，而 `## 数据来源` 章节又只列 2 项 —— 两处相互矛盾，读者无法判断哪些数字有数据支撑。这构成对方法论的**夸大陈述**，同时使红线 **#6「每份报告附数据来源清单」**流于形式（清单未覆盖报告所声称使用的数据）。
- **最小修复建议**：
  1. `generator.py:106-113` / `130-140` 的表格增加一列「本次运行状态」，取值 `已取数 / 未取数（走 fallback）`，由 `score_df` 的 `degraded_dimensions` 动态填充；
  2. `DATA_SOURCES`（`generator.py:29-32`）改为运行时动态生成：只列本次实际调用过的 Tushare 接口，并附接口名 + 取数日期；
  3. 数据来源章节补一句授权声明：`本报告全部数据经 Tushare Pro 官方 SDK 依授权取得，未使用任何爬虫或非官方接口。`

---

## 条件通过（建议改进，不阻塞「修复后发布」，建议同批修完）

1. **【P1】补正文表格顶部的第二处红色警示** — oracle 原文明确要求「报告头部 **+ 排序结果顶部** 各加一条红色警示」。当前仅 `generator.py:89` 一处（report:8），而公司画像表格从 report:63 开始，中间隔 55 行；读者直接跳到表格时看不到任何警示。建议 `generator.py:147`（`## 公司画像` 标题）之后、以及每个层级小节表格前，重复渲染一次 `RED_WARNING`（或其精简版）。

2. **【P1】去掉正文遗留的「清单」一词** — `generator.py:206`：`> 注：清单中的部分公司可能处于停牌或交易异常状态…`（report:739）。oracle 防线 #2 要求「去『清单』一词」。修复：改为「本报告中的部分公司…」。同时该脚注与强制打回 #1 存在事实冲突，应一并调整为：`本报告未对停牌状态做实时校验，部分公司可能处于停牌或交易异常状态，停牌期间不可交易。`

3. **【P2】数据快照日期不可溯源** — `scoring.py:625-626`：`snapshot_date = datetime.now(timezone.utc).strftime("%Y%m%d")`，即**评分运行日**而非数据 as-of 日。而概念数据实际取自 `fetcher.resolve_trade_date()` 回溯出的 `trade_date`（可能早 1-3 个日历日）。report:5「数据快照：20260821」因此不是真实的数据基准日，削弱红线 **#3 可公开溯源**。建议将 ingest 阶段的 `trade_date` 透传到 `ai_score.snapshot_date` 与报告头部。

4. **【P2】应用层 415 行单表降序仍具排序观感** — `generator.py:158`。虽然排序键是分类性质的 `ai_content_score`（合规），但 415 行连续降序在视觉上仍构成一个隐含名次表。建议进一步降噪：把 `ai_content_score` 分档（如 100 / 70-99 / 40-69 / <40 四档），**档内按 `ts_code` 升序**，表头改为「AI 含量分档」。这会彻底消除「组内第一名」概念，且不损失研究价值。

5. **【P2】缺少持牌资质的正面声明** — 当前免责声明（`generator.py:34-39`）只有「不构成投资建议」的**否定式**表述，缺少**肯定式**资质澄清。建议在 DISCLAIMERS 首位插入：
   `**本报告由非持牌主体的自动化研究程序生成，生成方未取得中国证监会核准的证券投资咨询业务资格，不得作为任何投资决策依据。**`
   这比单纯免责更能划清《证券、期货投资咨询管理暂行办法》下的边界。

6. **【P2】缺少传播范围限制条款** — 红色警示句含「仅供内部研究学习」（部分覆盖），但免责声明段无独立的传播限制。报告文件位于代码仓库内，若仓库转为公开，性质将从「内部研究」变为「向不特定对象提供」。建议在免责声明末尾补：`本报告仅供生成者本人内部研究使用，不得公开发布、转载、分发或用于任何商业用途。`

7. **【P3】未分类表的风险标签列硬编码为「—」** — `generator.py:201`：`f"| ... | {row.get('integration_tier') or '—'} | — |"`，与主表（`generator.py:176` 解析真实 tags）行为不一致。本次报告因无未分类公司未暴露，但属潜在的风险信息丢失。建议复用主表的标签解析逻辑。

8. **【P3】`ai_concept_whitelist.yaml` 的核心/泛分级缺来源依据注释** — 「人工智能/AIGC/大模型」等 8 个核心概念与「智能驾驶/汽车芯片/机器人」3 个泛概念的划分是人工判断。建议在 yaml 内补 `rationale` 字段说明分级依据，确保该主观判断可审计（当前分级本身合理，仅缺留痕）。

---

## 关键措辞 grep 结果

### 命令 1：`src/report/` + `reports/` 方向性措辞扫描

```
$ grep -rE "买入|卖出|目标价|必涨|抄底|逃顶|妖股|牛股|黑马|投资价值|预期收益|年化收益|推荐|清单|榜单|排名|排行" src/report/ reports/

src/report/generator.py:6:  合规防线 2: 标题改为「多维数据画像」（去「清单」）              [代码注释]
src/report/generator.py:7:  合规防线 3: 风险标签不名次化呈现（不输出「最危险 Top N」）      [代码注释]
src/report/generator.py:35: **本报告不构成投资建议。** ... 不构成对任何证券的买入、卖出或持有建议。   [否定句·免责]
src/report/generator.py:36: ... AI 含量评分高的公司不代表投资价值高；评分仅用于研究分类与画像。    [否定句·免责]
src/report/generator.py:43: ⚠️ **红色警示**：... **不代表投资价值排序**，                    [否定句·警示]
src/report/generator.py:44: 任何名次都不构成买入/卖出建议。本报告仅供内部研究学习，不构成任何投资建议。 [否定句·警示]
src/report/generator.py:78: # 合规防线 2：标题改为「多维数据画像」（去「清单」）              [代码注释]
src/report/generator.py:121: - AI 含量评分高的公司**不代表投资价值高**；评分仅用于研究分类与画像  [否定句·免责]
src/report/generator.py:206: > 注：清单中的部分公司可能处于停牌或交易异常状态，停牌期间不可交易。  [★ 唯一实质命中]

reports/ai-stocks-2026-08-21.md:8:   ...**不代表投资价值排序**，任何名次都不构成买入/卖出建议...   [否定句·警示]
reports/ai-stocks-2026-08-21.md:37:  - AI 含量评分高的公司**不代表投资价值高**...                [否定句·免责]
reports/ai-stocks-2026-08-21.md:739: > 注：清单中的部分公司可能处于停牌或交易异常状态...          [★ 唯一实质命中]
reports/ai-stocks-2026-08-21.md:745: **本报告不构成投资建议。**...不构成对任何证券的买入、卖出或持有建议。 [否定句·免责]
reports/ai-stocks-2026-08-21.md:746: ...AI 含量评分高的公司不代表投资价值高...                    [否定句·免责]
```

### 命令 2：名次化措辞专项扫描（防线 #3）

```
$ grep -rE "最危险|风险排名|风险榜|Risk Top|危险 Top|高风险公司排名" src/ reports/ config/
（0 命中）
```

### 命令 3：未授权数据源扫描（红线 #5）

```
$ grep -rE "requests|urllib|http://|BeautifulSoup|selenium|akshare|eastmoney|sina|xueqiu" src/
src/report/generator.py:30: "Tushare Pro（https://tushare.pro）— 股票基本信息、概念归属"   [数据来源标注文本，非请求代码]
（其余 0 命中）

$ grep -E "import|pro_api" src/data/fetcher.py
src/data/fetcher.py:75:  import tushare as ts
src/data/fetcher.py:80:  pro = ts.pro_api(token)
```

### 评估

- **方向性措辞：零实质命中。** 13 处命中中，11 处位于**否定句**（「不构成买入、卖出或持有建议」「不代表投资价值高」「不代表投资价值排序」）或**代码注释**中，属于合规文案本身，是**应当保留**的表述，不构成违规。
- **`目标价 / 必涨 / 抄底 / 逃顶 / 妖股 / 牛股 / 黑马 / 预期收益 / 年化收益 / 推荐 / 榜单 / 排名 / 排行`：全部 0 命中。** 系统全程未出现任何收益承诺或方向性判断。
- **唯一实质命中**：`generator.py:206` / report:739 的「**清单**」一词 —— 触及 oracle 防线 #2「去『清单』一词」，属条件通过 #2，一词替换即可闭环。
- **数据源合规：通过。** 唯一网络出口是 `tushare` 官方 SDK + 官方 token；无任何 HTTP 直连、爬虫库、第三方非官方财经接口。红线 #5 无风险。

---

## E. 整体评估：v0.2 是否实质性构成投资咨询？

### 结论：**否 —— 当前实现不构成投资咨询。** oracle 的「多因子加权排序实质接近量化荐股」判断在 v0.2 已被有效化解。

**独立判断依据（三条，均可验证）：**

1. **排序键的性质已从「收益因子」换成「分类因子」。** oracle 的担忧针对的是「按综合分（含 Piotroski/QMJ 系财务/估值/成长/地位因子）降序」。而 `generator.py:158` 的实际排序键是 `ai_content_score = (0.25×concept + 0.15×layer)/0.40` —— **其两个输入 `concept`（概念归属）与 `layer`（产业链层级）都是分类学/相关度指标，不含任何收益预测因子**。这在性质上等同于「搜索结果按相关度排序」，而非「按投资吸引力排序」。真正的选股因子（财务 20%/估值 10%/地位 15%/成长 15%）已被**移出排序键、仅作展示列**——这是本次改造最关键的合规位移，且是实质性的而非文字性的。
2. **输出形态已从「推荐名单」退化为「产业链名录」。** 无综合分列、无名次列、无 Top N 截断（663 家全量呈现）、按产业层级分组、无公司简称仅 ts_code。一份把全部 663 家成分股逐一列出、不做任何筛选与截断的表格，其「推荐」语义强度接近于零 —— **不筛选，就没有「被选中」的暗示**。
3. **零方向性措辞 + 三重免责覆盖。** 见 grep 结果；且警示句/免责声明在代码中为无条件拼接，无开关可绕过。

**但存在 oracle 未识别的新暴露面（5 条）：**

1. **【最高】虚假无风险陈述** —— 强制打回 #1。这是本次审查最重要的发现：**监管风险的重心已从「排序=荐股」转移到「陈述=不实」**。「某公司无风险标签」是一个可被证伪的**事实性陈述**，其暴露面比「排个名次」更直接，且免责声明**无法覆盖事实性错误**（免责声明只能免除意见责任，不能免除虚假陈述责任）。650 行「（无）+ 风险子分 100」的规模使其成为阻塞项。
2. **【高】中性 50 占位值冒充真实评分** —— 强制打回 #2。全表 `50.0` 是编造值，且「数据完整度」列因 `scoring.py:592` 三元逻辑缺陷（`L3` 分支不可达）完全失效，读者无从判断可信度。
3. **【中高】方法论夸大** —— 强制打回 #3。宣称使用 5 类财务/估值/公告接口，实际零调用。
4. **【中】持牌资质未正面声明** —— 条件通过 #5。只有否定式「不构成投资建议」，缺肯定式「未取得投资咨询业务资格」。后者才是《证券、期货投资咨询管理暂行办法》语境下的关键澄清。
5. **【中】数据快照日期 = 运行日而非数据 as-of 日** —— 条件通过 #3，削弱可溯源性。

### 「评分排序 + 层级分组 + 三子分呈现」是否足够防御？

**对「变相荐股」维度：足够。** 5 条防线全部落地，且**每条都有 pytest 回归测试锁死**（`tests/test_generator.py:61/76/86/101/124`），可抵御后续版本的静默回退——这是防线可持续性的关键，也是本次实现优于纯文档承诺的地方。

**对「误导性数据呈现」维度：不足。** 5 条防线**全部瞄准「排序是否暗示推荐」，没有任何一条覆盖「展示出来的数字是不是真的」**。这是防线体系的结构性盲区，也是强制打回 #1/#2/#3 得以同时存在的根因。

### 建议新增第 6 条合规防线（提交主代理裁决）

> **防线 #6（数据真实性）：任何由 fallback 中性值、未评估状态或无权限接口产生的数值，报告层必须以 `N/A` 或 `⚠️` 显式呈现，禁止以与真实计算结果相同的裸数字格式渲染。**
> 配套红线检查：`报告中是否存在「未评估项被渲染为已评估结果」`，若有则打回。
> 配套回归测试：构造全空数据上下文 → 断言报告中不出现裸 `50.0` / 裸 `（无）` / 裸 `100`。

此防线可一次性关闭强制打回 #1/#2/#3 的共同根因，建议纳入 v0.2 验收标准。

---

## 一句话给用户

**"v0.2 需修复后发布 —— oracle 的 5 条反荐股防线已全部落地且有测试锁死（这部分做得好），但报告目前向读者呈现了 650 行『风险标签（无）+ 风险子分 100』和全表『基本面质量 50.0』，而这些数字背后根本没有取过数；这是事实性错误陈述，免责声明救不了，必须先修 3 项强制打回（风险标签三态化、fallback 值加 ⚠️ 标记、数据来源清单与方法论表对齐）才能使用，修完可发。"**

---

*审查完成时间：2026-08-21 · 审查依据：《证券、期货投资咨询管理暂行办法》边界原则 + 项目内部合规红线 8 条 + `plans/oracle-review-v0.2.md` 合规防线 5 条*
*本审查为内部合规检查意见，不替代专业法律意见；涉及持牌资质、公开传播定性等边界问题，建议咨询专业法律人士。*
```

---

审查完成。核心结论：

**oracle 5 条防线全部通过**（5/5），且每条都有 pytest 回归测试锁死，「排序=变相荐股」这条主要暴露面已被实质性关闭——关键位移在于排序键从「6 因子综合分」换成了「concept + layer 构成的分类型 AI 含量子分」，不含任何收益预测因子。

**但发现 oracle 未识别的新暴露面**，3 项强制打回：
1. `scoring.py:474-482` + `cli.py:178` — 5 个风险标签因 `dict.get(key, False)` 默认值被静默判为「未触发」，导致报告 650 行显示「（无）+ 风险子分 100」，而实际只有 `st` 被真实评估过。这是事实性错误陈述，免责声明无法覆盖。
2. `scoring.py:592` — tier 三元表达式 `L3` 分支不可达，「数据齐全」与「4 维全缺」都返回 `L1`，导致全表 `50.0` 占位值以真实评分格式呈现且无任何标记。
3. `generator.py:29-32` vs `106-140` — 方法论表宣称 5 类财务接口，`cmd_ingest` 实际零调用。

并建议新增**防线 #6（数据真实性）**，一次性关闭这三项的共同根因。