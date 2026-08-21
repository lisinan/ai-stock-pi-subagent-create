# A 股 AI 产业链投研分析系统 — v0.2 多维评分规则架构方案

> 版本：v0.2（多维评分规则）
> 作者：quant-architect
> 状态：草案，待 oracle 审核
> 适用范围：内部研究学习，**不构成任何投资建议**
> 前置依赖：`architecture-v0.1.md`、`oracle-review.md`、`worker-handoff.md`（v0.1 → v0.1.3 历史）

---

## 0. 概述与设计原则

v0.1.3 已跑通 2 维评分（概念归属 60% + 产业链层级 40%），产出 0–100 整数分，791 条 `stock_concept` 关系、663 家 AI 概念公司。v0.2 将 2 维扩展为**「6 个正向维度 + 1 个反向风险维度」**，核心目标是：**把「AI 含量」这一分类信号，与「财务/估值/成长/地位/风险」等基本面质量信号解耦，形成可解释、可复现、合规的多维画像。**

四条铁律（贯穿全文）：

1. **评分是「研究分类」不是「投资价值判断」**：综合分高 ≠ 值得买。报告必须把「AI 含量子分」与「基本面质量子分」分开展示，任何单一数字都不得被解读为荐股。
2. **可解释**：每个维度、每个子信号、每个阈值、每次归一化，都在 `ai_score.detail` JSON 里留痕，分析师能逐项复核到原始字段值。
3. **可复现**：同输入（同快照 + 同规则版本）必出同输出；规则全部版本化并 SHA256 入 `ai_score.keyword_version`。
4. **优雅降级**：任何字段缺失/无权限都只降级、标注，**不抛错、不静默填充**，更不因缺数据把某家公司整体置 0。

---

## 1. 评分维度定义

### 1.0 总权重与总分公式

| 维度 | 英文标识 | 权重 | 类型 |
|---|---|---:|---|
| AI 业务含量 | `concept` | 25% | 正向（分类） |
| 产业链层级 | `layer` | 15% | 正向（分类） |
| 财务质量 | `financial` | 20% | 正向（质量） |
| 估值合理性 | `valuation` | 10% | 正向（质量，权重最低） |
| 行业地位 | `industry` | 15% | 正向（质量） |
| 成长性 | `growth` | 15% | 正向（质量） |
| **风险信号** | `risk` | **反向扣分，不计入 100%** | 反向（安全阀） |
| **合计** | — | **100%**（6 个正向维度） | — |

**总分公式**（伪代码，非实现代码）：

```
positive_total = 0.25*concept_score + 0.15*layer_score + 0.20*quality_score
               + 0.10*valuation_score + 0.15*position_score + 0.15*growth_score
risk_penalty   = Σ(命中风险标签的扣分值)        # 恒 ≤ 0
risk_score     = clamp(100 + risk_penalty, 0, 100)
final_score    = clamp(round(positive_total + risk_penalty), 0, 100)   # 0-100 整数
```

**缺失维度降级规则**：某一维度整体无数据时（如无 `daily_basic` 权限导致估值维全缺），该维度得分填 **中性 50**，并在 detail 中记录 `"fallback": "neutral_50_no_data"` 与缺失原因。**不做权重重归一化**——因为重归一化会让不同数据完整度的公司横向不可比（A 公司 6 维、B 公司 3 维时，同一维度的相对影响被偷偷放大）。中性 50 保证权重恒为 100%，可比、可复现、可解释。子信号级缺失同理：单信号缺失填 50，不把整个维度置 0。

### 1.1 AI 业务含量（`concept`）— 25%

| 项 | 内容 |
|---|---|
| 维度名 | AI 业务含量（AI Business Content） |
| 权重 | 25% |
| 依据字段 | `stock_concept.concept`（来自 Tushare `concept_cons` 快照）；可选 `stock_concept.con_weight`（成分权重，Tushare 1.4.29 `concept_cons` 返回 `con_weight`） |
| 归一化 | 按命中 AI 概念**数量**分档：`0→0`、`1→60`、`2→80`、`3→90`、`≥4→100`。若拿到 `con_weight`，改用加权和：`concept_score = clamp(round(100 * Σ con_weight / 参考上限), 0, 100)`（参考上限取池内 P95 或固定值，规则版本化） |
| 加分规则 | 命中概念数越多越高（广度）；`con_weight` 越高越高（深度）。不再用 v0.1 的「核心/边缘二分」——那个二分在 v0.1.3 正交性清理后已退化到只剩 2 个词，导致寒武纪等龙头 `concept_score=0`（见 `worker-handoff.md` v0.1.3 已知权衡） |
| 减分规则 | 无（纯计数，不因"没命中某概念"扣分） |
| 可解释性 | detail 记录 `matched_concepts`（命中的全部概念名列表）、`matched_count`（数量）、每个概念的 `con_weight`（若有） |

> **关键修复**：v0.2 的 `concept` 维直接消费 `stock_concept` 表里**已经被 ingest 阶段过滤为 AI 概念的真实概念名**（「算力芯片」「AI大模型」「多模态AI」「智能驾驶」「汽车芯片」等），不再依赖 `keywords.yaml` 的「核心/边缘」词表去二次判定。`keywords.yaml` 在 v0.2 降级为 **ingest 阶段的概念白名单**（决定拉哪些概念），不再参与 scoring 的计分——从根上解除 v0.1.3 的「概念维 0 分」问题。

### 1.2 产业链层级（`layer`）— 15%

| 项 | 内容 |
|---|---|
| 维度名 | 产业链层级（Industry Chain Layer） |
| 权重 | 15%（由 v0.1.3 的 40% 下调） |
| 依据字段 | `stock_concept.concept` → `chain.py LAYER_RULES`（固定映射表，子串匹配，沿用 v0.1.3） |
| 归一化 | 基础分直接映射：`算力=100`、`模型=100`、`应用=70`、`数据=60`、`基础设施=60` |
| 加分规则 | 命中「算力/模型」层记满分（离 AI 核心技术栈最近） |
| 减分规则 | 无；未命中任何层 → 该维度记 0（但该股仍可凭其他维度得分） |
| 可解释性 | detail 记录 `assigned_layer`、`layer_score`、命中的 `LAYER_RULES` 关键词、判定用的概念名 |

> **语义澄清（合规）**：层级基础分是「AI 产业链**核心度**」度量（越靠算力/模型越核心），**不是**「哪一层更值得投资」。应用层的公司可能比算力层公司基本面更优，这由财务/估值/成长维度表达，不与层级混淆。

### 1.3 财务质量（`financial`）— 20%

| 项 | 内容 |
|---|---|
| 维度名 | 财务质量（Financial Quality） |
| 权重 | 20% |
| 依据字段 | `fina_indicator.roe`（净资产收益率）、`fina_indicator.grossprofit_margin`（销售毛利率）、`fina_indicator.netprofit_margin`（销售净利率）、`fina_indicator.debt_to_assets`（资产负债率）、`fina_indicator.ocfps`（每股经营现金流）——全部需 **2000 积分** |
| 归一化 | Piotroski 风格复合打分：5 个信号各自映射 0–100 后**等权平均**（每个 20%） |
| 加分规则 | 见下方子信号阈值表 |
| 减分规则 | 任一子信号为负或超阈值记低分（不额外叠加惩罚，只体现在该信号得分） |
| 可解释性 | detail 记录 `quality_score` + 5 个子信号**原始值** + 每个子信号的**得分** |

**财务质量子信号阈值表（v0.2 初版，规则版本化后可调）**：

| 子信号 | 100 | 80 | 60 | 40 | 0 |
|---|---:|---:|---:|---:|---:|
| ROE（%） | ≥15 | 10–15 | 5–10 | 0–5 | <0 |
| 毛利率（%） | ≥40 | 30–40 | 20–30 | 10–20 | <10 |
| 净利率（%） | ≥20 | 10–20 | 5–10 | 0–5 | <0 |
| 资产负债率（%） | ≤40 | 40–60 | 60–80 | 80–90 | >90 |
| 经营现金流（ocfps） | >0 且 ≥eps×0.8 | >0 | ≈0 | — | <0 |

> 注：毛利率/净利率为**绝对值阈值**（初版），因为 AI 概念股池内跨行业（芯片 vs 软件 vs IDC）毛利率口径差异大，v0.2 先取绝对值、v0.5 引入「申万行业分位数」校正。资产负债率对金融类（银行/券商）不适用——本池 AI 概念股基本为科技/制造，暂不特殊处理，但保留 `industry` 字段留作 v0.5 分行业豁免。

### 1.4 估值合理性（`valuation`）— 10%

| 项 | 内容 |
|---|---|
| 维度名 | 估值合理性（Valuation Reasonableness） |
| 权重 | 10%（正向维度中最低，理由见 §2） |
| 依据字段 | `daily_basic.pe_ttm`（滚动市盈率）、`daily_basic.pb`（市净率）、`daily_basic.total_mv`（总市值，兼用于 §1.5）——需 **2000 积分**；`peg = pe_ttm / 净利增速`（净利增速来自 §1.7，缺失则跳过） |
| 归一化 | 分板块映射（ADR-011），三个信号各 0–100 后等权（PEG 缺失时 PE/PB 各 50%） |
| 加分规则 | 估值落在温和区间（PE 20–40、PB ≤3、PEG ≤1）记高分 |
| 减分规则 | **亏损（pe_ttm<0）直接记 0 并标记 `loss_making`**；PE>100 记 20；PB<0 记 0 |
| 可解释性 | detail 记录 `valuation_score` + `pe`/`pb`/`peg` 原始值 + 采用的板块口径 |

**估值子信号阈值表**：

| 子信号 | 100 | 80 | 60 | 40 | 20 | 0 |
|---|---:|---:|---:|---:|---:|---:|
| PE_ttm | ≤20 | 20–40 | 40–60 | 60–100 | >100 | <0（亏损） |
| PB | ≤3 | 3–6 | 6–10 | — | >10 | <0 |
| PEG | ≤1 | 1–2 | 2–3 | >3 | — | 负（增速<0 或亏损） |

> **合规要点**：估值分高仅表示「估值处于相对温和区间」，**绝不等于「值得买入」**。AI 龙头（如寒武纪）普遍高 PE 或亏损，估值分会很低——这是**特征描述**而非买卖信号，报告须明确写明。该维度权重压到 10%，就是为了弱化其「便宜=好」的导向性。

### 1.5 行业地位（`industry`）— 15%

| 项 | 内容 |
|---|---|
| 维度名 | 行业地位（Industry Position） |
| 权重 | 15% |
| 依据字段 | `daily_basic.total_mv`（总市值，2000 积分）；`fina_mainbz`（主营业务构成，**5000 积分**，用于 AI 主营占比） |
| 归一化 | 两个子信号加权合成：`position_score = 0.6 × 市值分位分 + 0.4 × AI主营占比分`（AI 占比缺失时市值分位占 100%） |
| 加分规则 | 市值在 AI 概念股池内处前 10% → 100；主营构成中 AI 相关业务占比高 → 高分 |
| 减分规则 | 市值后 25% → 20；AI 主营占比低 → 低分（但该股仍保留在其他维度） |
| 可解释性 | detail 记录 `position_score` + `market_cap_rank`（池内市值降序排名，1=最大）+ `main_business_ai_ratio`（0–1，缺失记 `null`） |

**市值分位映射**（在 AI 概念股池内，按 `total_mv` 降序）：

| 分位 | 前 10% | 10–25% | 25–50% | 50–75% | 后 25% |
|---|---:|---:|---:|---:|---:|
| 得分 | 100 | 80 | 60 | 40 | 20 |

**AI 主营占比**：`fina_mainbz` 返回主营构成明细（业务名称 + 收入占比），用 `AI 业务关键词`（复用 ingest 概念白名单，见 §4）对业务名称做子串匹配，命中的收入占比求和 → `main_business_ai_ratio`，映射 `ratio × 100`（0–100）。

### 1.6 风险信号（`risk`）— 反向扣分（安全阀）

| 项 | 内容 |
|---|---|
| 维度名 | 风险信号（Risk Signals） |
| 权重 | 反向扣分，不计入正向 100% |
| 依据字段 | 多接口（见 §5 风险标签表） |
| 归一化 | `risk_score = clamp(100 + Σ扣分, 0, 100)`，`risk_penalty = Σ扣分（≤0）` |
| 加分规则 | 无（风险维度只扣不加，避免"无风险"被隐式奖励） |
| 减分规则 | 每命中一个风险标签独立扣分（0–5 个标签/家，见 §5） |
| 可解释性 | detail 记录 `risk_score` + `risk_tags`（命中的标签名列表）+ `risk_penalty`（扣分合计）+ 每个标签的触发依据 |

### 1.7 成长性（`growth`）— 15%

| 项 | 内容 |
|---|---|
| 维度名 | 成长性（Growth） |
| 权重 | 15% |
| 依据字段 | `fina_indicator.or_yoy`（营收同比）、`fina_indicator.netprofit_yoy`（净利同比）——2000 积分；`income.revenue` 多期（近 3 年年报，算 CAGR）——2000 积分 |
| 归一化 | 三个子信号加权：`growth_score = 0.4 × 营收同比分 + 0.3 × 净利同比分 + 0.3 × CAGR分` |
| 加分规则 | 见下方阈值表 |
| 减分规则 | 增速 <0 记 0（负增长不额外惩罚，只记 0） |
| 可解释性 | detail 记录 `growth_score` + `revenue_yoy` + `netprofit_yoy` + `revenue_cagr_3y` 原始值 |

**成长性子信号阈值表**：

| 子信号 | 100 | 80 | 60 | 40 | 0 |
|---|---:|---:|---:|---:|---:|
| 营收同比（%） | ≥30 | 20–30 | 10–20 | 0–10 | <0 |
| 净利同比（%） | ≥30 | 20–30 | 10–20 | 0–10 | <0 |
| 3 年营收 CAGR（%） | ≥25 | 15–25 | 5–15 | 0–5 | <0 |

---

## 2. 权重分配论证

权重不是拍脑袋，按「信号强度 + 学术证据 + 本系统命题 + 合规边界」四重约束推演。

**（1）AI 业务含量 25% —— 本系统命题，权重最高，但不能再高。**
这是「识别 A 股 AI 产业链」的核心命题，必须是第一权重。但它只是**分类信号**（"这家公司 AI 含量高不高"），不是**价值信号**（"这家公司值不值得研究"）。若再提高，系统会滑向"概念热度榜"，与合规底线冲突。故封顶 25%。

**（2）财务质量 20% —— 学术证据最强的价值因子，权重第二。**
Piotroski（2000）用 9 个二元财务信号构建 F-Score，证明财务质量对横截面收益有稳定区分度；Asness、Frazzini、Pedersen（2019）"Quality Minus Junk"（QMJ）因子进一步证实盈利质量/稳健性是独立风险溢价来源。财务质量是基本面画像的基石，权重应显著高于估值（估值噪声大、且贴近荐股红线）。

**（3）产业链层级 15% + 行业地位 15% —— 结构维度，各 15%。**
层级反映"公司在 AI 价值链条上的核心度"，行业地位反映"体量 + 业务纯度"。二者是 AI 产业链特有的结构性信息（通用多因子模型没有），合计 30% 恰好等于"分类维度（25% 概念 + 部分层级）"与"质量维度"之间的桥梁。层级从 v0.1.3 的 40% 降到 15%，是因为它已不再是唯二维度，且其信号与概念维有天然相关性，须抑制重复计分风险（oracle ADR-007 精神）。

**（4）成长性 15% —— AI 高成长阶段的必要维度，但成长常被估值透支。**
卖方基本面研究（中金/中信/华泰等行业比较框架）普遍把「成长性」列为科技股的三大支柱之一（成长 + 盈利质量 + 估值）。Mohanram（2005）G-Score 证明成长股需独立质量信号。但成长股高估值透支严重，故成长与估值各自只取 15%/10%，避免"追高"。

**（5）估值合理性 10% —— 正向维度中最低，合规考量占主导。**
估值维度天然隐含"便宜更好"的价值判断，是 6 个维度里最接近"荐股"信号的。学术上，Fama-French（1992/1993/2015）价值因子（HML）与盈利因子（RMW）证明估值有横截面解释力，但 AI 成长期公司估值噪声极大（大量负 PE/超高 PE）。因此**估值只取 10%，且定位为"反向校正/风险提示"而非"选股信号"**——它的主要作用是把"估值已严重透支"的公司往下拉，而不是把"便宜"的公司往上顶。

**（6）风险维度独立于 100% 之外 —— 监管逻辑。**
上交所/深交所《股票上市规则》的 ST/*ST 退市风险警示、证监会《证券期货投资者适当性管理办法》对风险揭示的要求，都指向同一件事：**风险必须是"减法"而不是"加权平均里的一项"**。把风险并进 100% 权重里，会允许"高 AI 含量 + 高成长"把"ST/连续亏损"的风险稀释掉，这在 A 股语境下不可接受。风险独立扣分、且可直接把总分压到 0，是合规安全阀。

**权重论证引用的权威来源**：
1. **Piotroski, J. (2000)** *"Value Investing: The Use of Historical Financial Statement Information to Separate Winners from Losers."* Journal of Accounting Research —— 财务质量复合打分的方法论源头。
2. **Fama, E. & French, K. (1992/1993/2015)** 三因子/五因子模型 —— 估值（HML）、盈利质量（RMW）、投资/成长（CMA）因子的学术基础。
3. **Asness, Frazzini & Pedersen (2019)** *"Quality Minus Junk."* —— 盈利质量作为独立因子的现代证据。
4. **Mohanram, P. (2005)** *"Separating Winners from Losers among Low Book-to-Market Stocks using Financial Statement Analysis."* —— 成长股质量信号。
5. **监管指引**：证监会《证券期货投资者适当性管理办法》（证监会令第 130 号）、《证券、期货投资咨询管理暂行办法》、沪深交易所《股票上市规则》（ST/*ST 风险警示）—— 约束"不得荐股/目标价"、要求风险揭示，支撑风险维度独立扣分的设计。

---

## 3. 数据依赖与获取可行性

### 3.1 Tushare 接口与积分门槛

| 接口 | 用途 | 积分门槛（约，**以 Tushare 官方为准，实现前须确认**） | 关键字段 |
|---|---|---|---|
| `stock_basic` | 股票基本信息、名称（判 ST） | 基础（注册即得 120 分） | `ts_code` `name` `industry` `list_date` `market` |
| `concept` / `concept_cons` | AI 概念与成分股（ingest） | 基础（120 分）；1.4.29 需 `trade_date` | `name` / `con_code` `con_name` `con_weight` |
| `daily` | 行情（判停牌、成交额） | 低（120 分起） | `trade_date` `close` `amount` |
| `daily_basic` | 估值 + 市值（估值维、行业地位维） | **2000 分** | `pe_ttm` `pb` `total_mv` |
| `income` | 营收/净利（财务、成长、风险维） | **2000 分** | `revenue` `n_income_attr_p` `end_date` |
| `balancesheet` | 商誉、资产负债（财务、风险维） | **2000 分** | `goodwill` `total_assets` `total_liab` |
| `cashflow` | 经营现金流（财务维，ocfps 备选） | **2000 分** | `n_cashflow_act` |
| `fina_indicator` | ROE/毛利率/净利率/同比（财务、成长维） | **2000 分** | `roe` `grossprofit_margin` `netprofit_margin` `debt_to_assets` `ocfps` `or_yoy` `netprofit_yoy` |
| `fina_mainbz` | 主营构成（行业地位维 AI 占比） | **5000 分** | 业务名称 + 收入占比 |
| `anns` | 公告（审计意见、大股东减持风险标签） | **5000 分** | 公告标题/类型 |

### 3.2 积分门槛带来的降级阶梯（五级）

| 层级 | 可用接口 | 可计算的维度 | 缺失维度处理 |
|---|---|---|---|
| L1（基础 120 分） | stock_basic + concept + daily | 概念 + 层级 + 风险（ST/停牌） | 财务/估值/地位/成长 → 中性 50 |
| L2（+2000 分） | + daily_basic | + 估值 + 行业地位（市值分位） | AI 主营占比缺失 → 市值分位占 100% |
| L3（+2000 分） | + income + balancesheet + fina_indicator | + 财务质量 + 成长 + 风险（亏损/商誉/营收） | 单信号缺失填 50 |
| L4（+5000 分） | + fina_mainbz | + 行业地位（AI 主营占比） | — |
| L5（+5000 分） | + anns | + 风险（审计意见/减持） | 无权限时该标签标 `N/A`，不扣分 |

### 3.3 财报口径对齐（沿用 oracle 必须修复 #2）

所有财务/成长维度统一取「**截至计算日已披露的同一报告期**」数据，用 `financials.ann_date` 对齐：
- 年报口径 `end_date=YYYY1231`（`report_type=1`）为优先；
- 中期/季报仅在年报未披露时作为降级补充，且**必须标注报告期**（避免"最新一期"混排导致 ROE/营收横向不可比）。

### 3.4 计算失败 fallback（不抛错）

- 接口无权限 → 对应维度中性 50 + `fallback` 标记；
- 字段为 NaN → 子信号填 50，detail 里该字段记 `null`；
- 除零（如 PEG 的净利增速为 0/负）→ PEG 子信号记 `null`，权重让渡给 PE/PB；
- 全部失败 → 该股仍输出一条记录，`score` 基于可得维度计算，`detail` 完整留痕，**绝不让异常中断整批**。

---

## 4. 关键词与规则的版本化

所有规则文件放 `config/`（版本化配置），**任何改动必须同步改版本号**，scoring 启动时计算**组合 SHA256** 写入 `ai_score.keyword_version`。

| 文件 | 内容 | 作用阶段 |
|---|---|---|
| `config/ai_concept_whitelist.yaml` | AI 概念白名单（ingest 用，扩展 v0.1.2 的 11 个关键词 → 完整清单：人工智能/AIGC/大模型/算力/光模块/芯片/智能驾驶/机器人/数据中心/液冷/多模态/具身智能/智能体/Agent/Sora/扩散模型/Transformer/CUDA 等） | ingest（决定拉哪些概念） |
| `config/layer_rules.yaml` | 五层映射表（从 `chain.py LAYER_RULES` 抽离，含层级基础分） | scoring（层级维） |
| `config/financial_thresholds.yaml` | 财务质量子信号阈值（§1.3 表） | scoring（财务维） |
| `config/valuation_thresholds.yaml` | 估值子信号阈值 + 板块口径（§1.4 表） | scoring（估值维） |
| `config/growth_thresholds.yaml` | 成长性子信号阈值（§1.7 表） | scoring（成长维） |
| `config/risk_rules.yaml` | 风险标签触发条件 + 扣分（§5 表） | scoring（风险维） |
| `src/industry/keywords.yaml` | 降级为 ingest 白名单的过渡文件（v0.2 迁移到 `ai_concept_whitelist.yaml`） | ingest |

**版本记录**：`ai_score.keyword_version = "v0.2-" + SHA256(所有 config/*.yaml 按文件名排序拼接)[:12]`。detail JSON 内额外记录 `rules_manifest`（每个规则文件的独立 SHA256），保证"某次评分用了哪一版财务阈值/风险标签"可逐文件回溯。

**阈值方法论**（写入 `config/README.md`）：
- **财务/成长阈值用「绝对值 + 可替换为分位数」**：v0.2 先取绝对值（简单、可解释、可复现），`config/financial_thresholds.yaml` 保留 `mode: absolute | quantile` 开关，v0.5 有足量历史数据后切到申万行业分位数。
- **行业地位用「市值分位」**：在 AI 概念股池内计算 `total_mv` 分位，随快照日变化，须与 `snapshot_date` 绑定。
- **风险标签阈值显式可读**：见 §5，全部在 `risk_rules.yaml` 里以「触发条件 + 扣分」形式声明，不含任何隐藏魔法数。

---

## 5. 风险标签体系

风险维度是**反向评分的安全阀**：每家公司独立命中 0–5 个标签，每个标签独立扣分，`risk_penalty` 求和后直接减在总分上（可把总分压到 0）。

| 风险标签 | 触发条件 | 数据来源（积分门槛） | 扣分 |
|---|---|---|---|
| ST / *ST | `stocks.name` 含 `ST` | stock_basic（基础） | **-20** |
| 停牌中 | `daily_quote` 最近 5 个交易日无成交记录 | daily（低） | -10 |
| 审计非标意见 | 审计意见非"标准无保留"（保留/无法表示/否定） | `anns`/年报（**5000 分**，无权限标 `N/A` 不扣） | -15 |
| 大股东减持 | 近 90 日大股东/董监高减持公告 | `anns`（**5000 分**，无权限标 `N/A`） | -10 |
| 商誉/净资产 > 50% | `balancesheet.goodwill / (total_assets - total_liab) > 0.5` | balancesheet（2000 分） | -10 |
| 营收 < 1 亿 | 最新年报 `income.revenue < 1e8` | income（2000 分） | -15 |
| 连续亏损 | 近 2 期 `income.n_income_attr_p < 0` | income（2000 分） | -15 |
| 高质押（可选） | 控股股东质押率 > 50% | 质押接口（高积分，无权限标 `N/A`） | -10 |
| 流动性差（可选） | 近 20 日均成交额 < 5000 万 | daily（低） | -5 |

**设计约束**：
- 每个标签**独立触发、独立扣分**，不设"标签数上限惩罚"（避免一个重度问题被多个轻问题稀释）；
- 触发阈值（5 日、90 日、50%、1 亿、2 期、5000 万）全部写进 `risk_rules.yaml`，版本化；
- 无权限的标签（审计意见、减持）**标 `N/A` 而非默认为"无风险"**，报告里显式提示"该风险项因数据权限未评估"；
- 停牌标签的数据判定与「报告停牌脚注」（v0.1.1 P1-2）复用同一逻辑，避免两处口径不一致。

---

## 6. 输出 schema

每家公司评分落 `ai_score.detail`（JSON 字符串），顶层 `score`/`layer` 字段保留（兼容 v0.1）：

```json
{
  "weights": {"concept": 0.25, "layer": 0.15, "financial": 0.20,
              "valuation": 0.10, "industry": 0.15, "growth": 0.15},
  "concept": {"concept_score": 80, "matched_concepts": ["算力芯片", "人工智能"], "matched_count": 2},
  "layer": {"layer_score": 100, "assigned_layer": "算力", "matched_keyword": "芯片"},
  "financial": {"quality_score": 85, "roe": 18.5, "gross_margin": 35.2,
                "net_margin": 12.0, "debt_to_assets": 30.0, "ocfps": 1.1,
                "sub_scores": {"roe": 100, "gross_margin": 80, "net_margin": 60,
                               "debt_to_assets": 100, "ocfps": 100}},
  "valuation": {"valuation_score": 70, "pe": 35.0, "pb": 4.2, "peg": 1.4,
                "sector": "growth"},
  "industry": {"position_score": 80, "market_cap_rank": 50, "main_business_ai_ratio": 0.3},
  "risk": {"risk_score": 90, "risk_tags": ["停牌"], "risk_penalty": -10,
           "unassessed_tags": ["审计非标意见", "大股东减持"]},
  "growth": {"growth_score": 90, "revenue_cagr_3y": 35.0, "revenue_yoy": 28.0,
             "netprofit_yoy": 25.0},
  "fallback": {"degraded_dimensions": []},
  "rules_manifest": {"financial_thresholds.yaml": "<sha12>", "...": "<sha12>"},
  "total_raw": 79.5,
  "final": 70
}
```

要点：
- 每个维度键名与 §1 表一一对应，`sub_scores` 记录子信号得分，`<field>` 记录原始值 → **分析师可逐项复核**；
- `risk.unassessed_tags` 显式列出"因无权限未评估"的标签，避免"无风险"假象；
- `total_raw` 为加权后浮点值，`final` 为四舍五入 + clamp 后的 0–100 整数（**排序键用 `score DESC, ts_code ASC`，即 `final`**）。

---

## 7. 排序与报告生成

### 7.1 排序键

```
ORDER BY score DESC, ts_code ASC
```
（`score` 即 `final`；同分按股票代码升序，保证可复现的确定性排序。）

### 7.2 报告新增章节

| 章节 | 内容 |
|---|---|
| 「多维评分方法」 | 6 个正向维度 + 1 个风险维度的权重表、每个维度的含义与阈值简述（从 `config/*.yaml` 生成，附规则版本号） |
| 「风险标签说明」 | 全部风险标签的「触发条件 + 扣分」表格（从 `risk_rules.yaml` 生成），并标注哪些标签因权限未评估 |
| 「公司清单」 | 按 score 降序，每行含：排名、代码、综合分、**AI 含量子分**、**主要风险标签**（取 `risk.risk_tags` 前 2 个 + `...`） |
| 「风险提示加强版」 | 新增固定句：**"AI 含量评分高的公司不代表投资价值高；评分仅用于研究分类。"** |

### 7.3 关键设计：拆两个子分，避免"综合分"误导

报告公司清单表必须**至少展示两个子分**（而非只给一个综合分）：

- **AI 含量子分** = 归一化的（概念 25% + 层级 15%）→ `(0.25*concept + 0.15*layer) / 0.40`，回答"这家公司 AI 纯度/核心度有多高"；
- **基本面质量子分** = 归一化的（财务 20% + 估值 10% + 地位 15% + 成长 15%）→ `(…) / 0.60`，回答"这家公司基本面画像如何"；
- **综合分** = 二者加权 + 风险扣分。

这样读者能一眼区分"AI 含量高但基本面差"（典型如高估值亏损的 AI 芯片股）与"AI 含量低但基本面稳"的公司，从机制上防止"综合分高 = 值得买"的误读。

---

## 8. 关键决策 ADR

### ADR-008：多维权重分配
- **Context**：v0.1.3 只有 2 维（概念 60% + 层级 40%），无法表达财务/估值/风险等基本面信号，且概念维在正交性清理后退化到 0 分。
- **Decision**：采用「6 正向（25/15/20/10/15/15）+ 1 反向风险」结构；概念维改消费 `stock_concept` 真实概念名计数，不再依赖 keywords.yaml 二分。
- **Consequences**：AI 含量（25+15=40%）与基本面质量（20+10+15+15=60%）两套信号在权重上分离；风险独立扣分；代价是阈值参数变多，必须全部版本化（§4）否则不可复现。

### ADR-009：财务质量维度计算方法
- **Context**：需要单一、可解释、有学术依据的财务质量分。
- **Decision**：Piotroski 风格——5 个信号（ROE/毛利率/净利率/资产负债率/经营现金流）各自 0–100 映射后等权平均；阈值先取绝对值，`mode` 开关预留分位数。
- **Consequences**：可解释（每个子信号留痕）、可复现；代价是绝对值阈值跨行业偏粗，v0.5 需切申万行业分位数。

### ADR-010：风险标签阈值
- **Context**：风险标签的触发条件与扣分值若散落在代码里，无法审计、无法复现。
- **Decision**：全部标签（触发条件 + 扣分）写入 `config/risk_rules.yaml`，版本化；无权限标签标 `N/A` 不默认为"无风险"；风险只扣不加。
- **Consequences**：风险维度可审计、可回放；代价是新增一个配置文件需维护，且 `anns` 等 5000 分标签在普通用户下长期 `N/A`。

### ADR-011：估值合理性跨行业处理
- **Context**：金融（看 PB/股息）、制造业（看 PE+PB）、互联网/科技（看 PS/PE+PEG）估值方法不同，AI 概念股池横跨芯片/软件/IDC。
- **Decision**：v0.2 统一用 `PE_ttm + PB + PEG` 三信号，亏损（PE<0）直接记 0 并标 `loss_making`；`industry` 字段仅作标注，暂不按金融/制造/互联网分桶（AI 池内几乎无金融股）。
- **Consequences**：简单可复现；代价是对少数跨界公司（如金融 IT）估值口径不够精细，v0.5 引入行业分桶 + 分位数。

### ADR-012：行业地位判定方法
- **Context**：需要"体量 + 业务纯度"表达公司在 AI 产业里的地位。
- **Decision**：市值分位（池内 `total_mv` 降序）占 60% + AI 主营占比（`fina_mainbz` 关键词匹配）占 40%；`fina_mainbz` 无权限时市值分位占 100%。
- **Consequences**：体量信号可靠（daily_basic 2000 分可拿）；业务纯度信号依赖 5000 分接口，普通用户下该子信号长期降级。

---

## 9. 合规校核清单

- [ ] 报告不含"建议买入/卖出/持有"
- [ ] 报告不含"目标价"
- [ ] 报告不含"预期收益 X%" / "年化收益 X%"
- [ ] 报告含 4 段免责声明（不构成投资建议 / 历史数据不代表未来 / 投资有风险 / 程序自动生成）
- [ ] 报告标题"研究观察清单"而非"推荐"
- [ ] 评分可解释（每个分项留痕：`sub_scores` + 原始字段值 + 规则版本）
- [ ] 评分可复现（同输入同输出：快照日期 + 规则 SHA256 锁定）
- [ ] 评分规则版本化（SHA256 入 `ai_score.keyword_version`，逐文件 `rules_manifest` 留痕）
- [ ] **新增：综合分旁必须展示「AI 含量子分」与「基本面质量子分」两个子分，防止单一数字被误读为荐股**
- [ ] **新增：报告含固定句"AI 含量评分高的公司不代表投资价值高；评分仅用于研究分类"**
- [ ] **新增：风险标签"无权限未评估"项显式标注 N/A，不得默认为"无风险"**

---

## 附：v0.2 交付物清单（供 worker 实现，非本架构产出）

- `config/ai_concept_whitelist.yaml`、`config/layer_rules.yaml`、`config/financial_thresholds.yaml`、`config/valuation_thresholds.yaml`、`config/growth_thresholds.yaml`、`config/risk_rules.yaml`（全部版本化）
- `src/industry/scoring.py` 重构为 7 维评分（6 正向 + 风险扣分）+ 规则加载 + 组合 SHA256
- `src/industry/chain.py` 的 `LAYER_RULES` 迁移到 `config/layer_rules.yaml`
- `src/data/fetcher.py` 新增 `daily_basic` / `income` / `balancesheet` / `fina_indicator` / `fina_mainbz` / `anns` 封装（带权限降级）
- `src/report/generator.py` 新增「多维评分方法」「风险标签说明」「主要风险标签列」「风险提示加强版」
- `tests/` 覆盖：7 维权重求和=100、风险扣分、缺失维度中性 50、可复现性、规则哈希、报告子分展示

---

## v0.2.1 — ADR-018 数据真实性防线（oracle 强制打回 #1/#2/#3 共同根因）

### Context

v0.2 部署后，compliance-officer 审查发现：oracle 5 条「反荐股」防线（防线 #1–#5）全部落地，但**监管风险的重心已从「排序=荐股」转移到「陈述=不实」**。

具体三个强制打回：

1. **虚假无风险陈述**（强制打回 #1）：`scoring.py:474-482` 五处用 `dict.get(key, False)` 默认值，导致 5 个风险标签（suspension / low_liquidity / high_goodwill / low_revenue / consecutive_loss）静默判「未触发」，报告 650 行显示「（无）+ 风险子分 100」是**事实性错误**。
2. **中性 50 占位值冒充真实评分**（强制打回 #2）：`scoring.py:592` tier 三元表达式缺陷 — `len(degraded)==0` 与 `len(degraded)==4` 都返回 L1，L3 分支不可达，全表 50.0 占位值无任何标记。
3. **方法论夸大**（强制打回 #3）：方法论表宣称 5 类财务接口，DATA_SOURCES 仅硬编码 2 项；`cmd_ingest` 实际零调用，方法论 vs 事实矛盾。

### Decision

**新增 ADR-018 数据真实性防线（合规防线 #6）**：

> 任何由 fallback 中性值、未评估状态或无权限接口产生的数值，报告层必须以 `N/A` 或 `⚠️` 显式呈现，**禁止以与真实计算结果相同的裸数字格式渲染**。

配套三项具体修复：

1. **风险标签三态化**：所有 9 标签统一走「None=未评估 / True=触发 / False=未触发」三态判定，未评估时显式加入 `unassessed_tags`，不静默归类为「未触发」。`risk_rules.yaml` 5 个新标签补 `na_fallback: true`。
2. **fallback ⚠️ 标记 + tier 真实分级**：scoring 改为 `0→L5 / 1→L4 / 2→L3 / 3→L2 / ≥4→L1`；report 渲染 fallback 子分时加 `⚠️` 后缀；在「公司画像」标题下插入运行态声明。
3. **DATA_SOURCES 动态生成**：方法论表加「本次运行状态」列（动态填充 `✅ 已取数` / `⚠️ 未取数`）；DATA_SOURCES 根据 `degraded_dimensions` 推断实际调用接口 + 授权声明。

### Consequences

- 报告可读性略下降（更多 N/A / ⚠️ 标记），但合规暴露面实质性关闭
- compliance-officer 验收时新增红线检查：「未评估项是否被渲染为已评估结果」
- 9 个新测试 + 1 个旧测试更新，共 **84 passed**（含 9 个 v0.2.1 专项）
- 真实数据跑通：650 行报告中「（无）」出现 0 次，「50.0 ⚠️」出现 663 次

### 配套实现清单（v0.2.1 已实施）

| 任务 | 状态 |
|---|---|
| `risk_rules.yaml` 5 标签补 `na_fallback: true` | ✅ |
| `scoring.py` 风险标签三态化 | ✅ |
| `scoring.py` tier 真实分级（修复 L3 不可达 bug） | ✅ |
| `scoring.py` numpy int64 → Python int（JSON 序列化） | ✅ |
| `generator.py` DATA_SOURCES 动态生成 | ✅ |
| `generator.py` 方法论表加「本次运行状态」列 | ✅ |
| `generator.py` 运行态声明（公司画像前） | ✅ |
| `generator.py` 风险子分⚠️ 标记 + 三态文案 | ✅ |
| `generator.py` 持牌资质正面声明（P2-3） | ✅ |
| `generator.py` 传播限制条款（P2-4） | ✅ |
| `generator.py` 表格前精简红色警示（P2-1） | ✅ |
| `generator.py` 去除「清单」一词（P2-2） | ✅ |
| `generator.py` 未分类表标签列不硬编码「—」（P2-5） | ✅ |
| `tests/test_v02_multi.py` 新增 9 个 v0.2.1 专项测试 | ✅ |
| `tests/test_generator.py` 适配新措辞（停牌脚注） | ✅ |

### Backlog（v0.5 处理）

- P2-3 数据快照日期用真实 trade_date 而非运行日（oracle 条件改进 #3）：`scoring.py:625-626` 的 snapshot_date 当前用 `datetime.now(timezone.utc)`，应透传 ingest 阶段的 trade_date
- P2-4 应用层 415 行单表降序观感：把 `ai_content_score` 分档（100 / 70-99 / 40-69 / <40）后档内按 ts_code 升序

---

> **合规声明**：本方案及后续产出仅供内部研究学习，不构成任何投资建议。所有数据来源于公开渠道（Tushare Pro、AkShare、巨潮资讯网等）。历史数据、评分结果与风险标签不代表未来表现。


---

## v0.3 — Tushare 8000 积分全量数据接入（ADR-019）

### Context

用户 Tushare 积分 = 8000（实测 L1+L2+L3 全通，仅 anns / 质押接口无权限）。v0.2.1 的 L1 fallback 全部可被真实数据替换。

### 实测接口能力

| 接口 | 状态 | 性能 |
|---|---|---|
| `daily_basic(trade_date, limit=None)` | ✅ | 全市场 5541 行 / 0.32s |
| `fina_indicator(ts_code, period, report_type)` | ✅ | 0.10s/家 |
| `income(ts_code, period, report_type)` | ✅ | 0.09s/家 |
| `balancesheet(ts_code, period, report_type)` | ✅ | 0.08s/家 |
| `fina_mainbz(ts_code, period)` | ✅ | 0.07s/家（13 行/家）|
| `top10_holders(ts_code)` | ✅ | 242 行/家（多期）|
| `major_news(ts_code, limit)` | ✅ | 3 行 |
| ❌ `anns` / `pro_bar` / 质押接口 | 无权限或接口重命名 | 永久 N/A |

### 关键决策

- **anns 接口重命名**：原 anns 接口在 Tushare 1.4.29 改名为不可用，**改用 `top10_holders` 时间序列检测减持**（hold_amount 下降 > 20% 触发）
- **审计非标** + **高质押**：永久 N/A，不扣分，标 `unassessed` 让 reader 看到
- **CAGR 计算**：拉 2022/2023/2024 三期 `income.revenue`，公式 `(r24/r22)^(1/2) - 1`（2 年跨度）
- **loss_making 中性 50**：亏损公司（PE<0）记 `loss_making_neutral` 标签，子信号 50 分（oracle P1-3 推荐）

### 实现发现 & 修复的 4 个 Bug

1. **`cleaner.clean_fina_indicator` 等3 个函数**：`pd.to_numeric` 把 `"688256.SH"` 转成 NaN，`dropna` 过滤掉整行 → 修复：只对真正数值列 to_numeric
2. **`scoring._industry_score`**：空 DataFrame 没有 `ts_code` 列 → 修复：先判断空再访问
3. **`scoring._valuation_score`**：同上
4. **`scoring._financial_score` / `_growth_score`**：同上

### 风险标签 9 个的真实化（v0.3）

| 标签 | 数据源 | 状态 |
|---|---|---|
| `st` | `stock_basic.name` | ✅ L1 |
| `suspension` | `daily_basic.turnover_rate == 0` | ✅ L2 |
| `low_liquidity` | `daily_basic.turnover_rate < 0.5` | ✅ L2 |
| `high_goodwill` | `balancesheet.goodwill / net_asset > 0.5` | ✅ L2 |
| `low_revenue` | `income.revenue < 1e8` | ✅ L2 |
| `consecutive_loss` | 最近 2 期 `income.n_income_attr_p < 0` | ✅ L2 |
| `major_shareholder_reduction` | `top10_holders` 时间序列 | ✅ L3 |
| `audit_non_standard` | 无 anns 接口 | ❌ 永久 N/A |
| `high_pledge` | 无质押接口 | ❌ 永久 N/A |

### 预期 v0.3 报告改进

- 风险子分 ⚠️ 标记：从 663 行 → 仅实际触发 + N/A 项
- 基本面 50.0 ⚠️：从 663 → 大幅减少
- 寒武纪 (688256.SH)：AI 含量 100 + 基本面 ~35（亏损扣分） + 风险 60（连续亏损扣 15）

### 数据完整性阶梯（v0.3 真实）

| Tier | 含义 | 用户场景 |
|---|---|---|
| L5 | 全维度齐全 | 8000 积分（本次运行）|
| L4 | 1 维缺 | 7000+ 积分 |
| L3 | 2 维缺 | 5000+ 积分（无 fina_mainbz）|
| L2 | 3 维缺 | 2000 积分（无 AI 主营 + 无审计）|
| L1 | 4+ 维缺 | 120 积分（v0.2.1）|

