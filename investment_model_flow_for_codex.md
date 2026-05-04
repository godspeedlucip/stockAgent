# 个性化股票投资建议模型流程说明（供 Codex 生成代码）

## 1. 项目目标

本模块用于根据用户画像、账户快照、当前持仓、分析任务和股票行情信号，生成个性化股票投资建议。

核心目标不是让 LLM 直接决定买卖，而是采用：

```text
规则/数学模型负责判断和计算；
LLM 负责理解用户意图和生成自然语言解释。
```

最终输出应写入 `strategy_advice` 表，并可用于飞书消息回复。

---

## 2. 总体架构

推荐采用三层架构：

```text
用户问题
  ↓
LLM 意图识别层
  ↓
仓位/风控模型层
  ↓
行情/信号模型层
  ↓
策略融合层
  ↓
LLM 报告生成层
  ↓
写入 strategy_advice + 回复用户
```

其中：

- LLM 不直接决定最终建议金额；
- 仓位模型是“刹车系统”；
- 信号模型是“油门系统”；
- LLM 是“解释层”和“交互层”。

---

## 3. 当前已有数据表

系统已有 5 张核心表：

1. `user_profile`：用户画像表
2. `account_snapshot`：账户快照表
3. `holdings`：持仓明细表
4. `analysis_tasks`：分析任务表
5. `strategy_advice`：策略建议表

建议新增 1 张行情信号表：

6. `stock_market_signal`：股票行情与交易信号表

---

## 4. 输入表结构

### 4.1 user_profile

| 字段名 | 含义 |
|---|---|
| `user_id` | 用户唯一 ID |
| `risk_profile` | 风险偏好：保守 / 平衡 / 激进 |
| `investment_horizon` | 投资周期：短期 / 中期 / 长期 |
| `max_drawdown_pct` | 用户可接受最大回撤 |
| `single_stock_position_limit_pct` | 单只股票仓位上限 |
| `total_position_limit_pct` | 总仓位上限 |
| `industry_concentration_limit_pct` | 行业集中度上限 |
| `max_single_trade_amount` | 单笔交易金额上限 |
| `allow_chasing` | 是否允许追涨 |
| `allow_bottom_fishing` | 是否允许抄底 |
| `allow_high_volatility` | 是否允许高波动标的 |
| `forbidden_categories` | 禁止品类 |
| `blacklist_stocks` | 黑名单股票 |
| `whitelist_stocks` | 白名单股票 |

---

### 4.2 account_snapshot

| 字段名 | 含义 |
|---|---|
| `snapshot_id` | 快照 ID |
| `user_id` | 用户 ID |
| `snapshot_date` | 快照日期 |
| `total_assets` | 总资产 |
| `available_cash` | 可用现金 |
| `stock_market_value` | 股票总市值 |
| `total_position_pct` | 当前总仓位比例 |
| `can_open_new_position` | 是否允许开新仓 |

---

### 4.3 holdings

| 字段名 | 含义 |
|---|---|
| `holding_id` | 持仓记录 ID |
| `user_id` | 用户 ID |
| `snapshot_id` | 所属账户快照 ID |
| `stock_code` | 股票代码 |
| `stock_name` | 股票名称 |
| `quantity` | 持股数量 |
| `cost_price` | 成本价 |
| `market_value` | 当前市值 |
| `asset_position_pct` | 该股占总资产比例 |
| `industry` | 所属行业 |

---

### 4.4 analysis_tasks

| 字段名 | 含义 |
|---|---|
| `task_id` | 任务 ID |
| `user_id` | 用户 ID |
| `stock_code` | 目标股票代码 |
| `stock_name` | 目标股票名称 |
| `user_query` | 用户原始问题 |
| `intent_type` | 用户意图：买入 / 加仓 / 减仓 / 观察 / 诊股 |
| `related_snapshot_id` | 关联账户快照 ID |
| `analysis_mode` | 分析模式 |

---

## 5. 建议新增表：stock_market_signal

该表用于提供行情、趋势、波动、择时等信号。

| 字段名 | 含义 |
|---|---|
| `stock_code` | 股票代码 |
| `stock_name` | 股票名称 |
| `trade_date` | 交易日 |
| `industry` | 行业 |
| `current_price` | 当前价格 |
| `price_change_pct_1d` | 1 日涨跌幅 |
| `price_change_pct_5d` | 5 日涨跌幅 |
| `price_change_pct_20d` | 20 日涨跌幅 |
| `ma5` | 5 日均线 |
| `ma20` | 20 日均线 |
| `ma60` | 60 日均线 |
| `distance_to_ma20_pct` | 当前价偏离 20 日均线比例 |
| `volatility_20d` | 20 日波动率 |
| `drawdown_60d_pct` | 60 日最大回撤 |
| `volume_ratio` | 量比 |
| `trend_score` | 趋势评分，建议范围 0-100 |
| `timing_score` | 择时评分，建议范围 0-100 |
| `risk_score` | 风险评分，建议范围 0-100，分数越高风险越高 |
| `signal_confidence` | 信号置信系数，建议范围 0-1 |
| `timing_signal` | 买入 / 等待 / 减仓 / 止损 |
| `is_st` | 是否 ST |
| `is_new_stock` | 是否次新 |
| `has_major_risk` | 是否存在重大风险 |
| `category_tags` | 股票标签，例如 ST、次新、高波动、题材股等 |

---

## 6. 输出表：strategy_advice

最终模型应输出以下字段：

| 字段名 | 含义 |
|---|---|
| `advice_id` | 建议 ID |
| `task_id` | 来源任务 ID |
| `user_id` | 用户 ID |
| `stock_code` | 股票代码 |
| `stock_name` | 股票名称 |
| `advice_time` | 建议生成时间 |
| `suitability` | 适配性结论 |
| `action` | 操作建议 |
| `suggested_position_pct` | 建议仓位比例 |
| `suggested_amount` | 建议金额 |
| `execution_style` | 执行方式 |
| `core_reason_1` | 核心理由 1 |
| `core_reason_2` | 核心理由 2 |
| `core_reason_3` | 核心理由 3 |
| `key_risk_1` | 主要风险 1 |
| `key_risk_2` | 主要风险 2 |
| `add_position_condition` | 加仓触发条件 |
| `reduce_position_condition` | 减仓触发条件 |
| `full_report` | 完整分析报告 |
| `confidence_level` | 置信等级：低 / 中 / 高 |
| `advice_status` | 建议状态 |

---

## 7. 模型 A：仓位/风控模型

### 7.1 模型定位

仓位模型不负责判断股票是否“好”，只负责判断：

```text
最多能买多少；
是否允许买入；
是否允许加仓；
是否需要减仓；
是否违反用户风险约束。
```

该模型不一定依赖实时价格，因为已有字段中包含：

```text
market_value
asset_position_pct
total_assets
available_cash
total_position_pct
```

---

### 7.2 硬性拒绝规则

以下规则优先级最高。

#### 规则 1：黑名单拒绝

如果目标股票在 `blacklist_stocks` 中：

```text
suitability = 不适合
action = 不操作
suggested_position_pct = 0
suggested_amount = 0
execution_style = 暂不参与
confidence_level = 高
```

#### 规则 2：禁止品类拒绝

如果目标股票命中 `forbidden_categories`，例如 ST、次新、高波动等：

```text
suitability = 不适合
action = 不操作
suggested_position_pct = 0
suggested_amount = 0
```

#### 规则 3：重大风险拒绝

如果 `stock_market_signal.has_major_risk = true`：

```text
suitability = 不适合
action = 不操作
```

#### 规则 4：总仓位超限

如果：

```python
total_position_pct >= total_position_limit_pct
```

且用户意图是 `买入` 或 `加仓`，则：

```text
suitability = 不适合新开仓
action = 观察
suggested_position_pct = 0
suggested_amount = 0
execution_style = 等待仓位释放
```

#### 规则 5：单股仓位超限

如果：

```python
current_stock_position_pct >= single_stock_position_limit_pct
```

且用户意图是 `买入` 或 `加仓`，则：

```text
action = 不加仓 / 观察
suggested_position_pct = 0
suggested_amount = 0
```

如果超限较多，例如：

```python
current_stock_position_pct > single_stock_position_limit_pct * 1.2
```

则：

```text
action = 减仓
suitability = 仓位偏高
```

#### 规则 6：行业集中度超限

计算目标行业当前占比：

```python
current_industry_position_pct = sum(
    h.asset_position_pct
    for h in holdings
    if h.industry == target_industry
)
```

如果：

```python
current_industry_position_pct >= industry_concentration_limit_pct
```

且用户意图是 `买入` 或 `加仓`，则：

```text
suitability = 行业集中度偏高
action = 观察 / 不加仓
```

---

### 7.3 风险偏好到基础仓位映射

#### 保守型

```python
risk_based_position_pct = min(0.02, single_stock_position_limit_pct * 0.5)
```

#### 平衡型

```python
risk_based_position_pct = min(0.05, single_stock_position_limit_pct * 0.7)
```

#### 激进型

```python
risk_based_position_pct = min(0.10, single_stock_position_limit_pct)
```

如无法识别风险偏好，默认按 `平衡型` 处理。

---

### 7.4 最大可买金额计算

核心公式：

```python
max_allowed_amount = min(
    user_profile.max_single_trade_amount,
    account_snapshot.total_assets * total_position_room,
    account_snapshot.total_assets * single_stock_room,
    account_snapshot.total_assets * industry_room,
    account_snapshot.available_cash,
    account_snapshot.total_assets * risk_based_position_pct,
)
```

其中：

```python
total_position_room = max(
    user_profile.total_position_limit_pct - account_snapshot.total_position_pct,
    0,
)

single_stock_room = max(
    user_profile.single_stock_position_limit_pct - current_stock_position_pct,
    0,
)

industry_room = max(
    user_profile.industry_concentration_limit_pct - current_industry_position_pct,
    0,
)
```

建议仓位比例：

```python
max_allowed_position_pct = max_allowed_amount / account_snapshot.total_assets
```

---

## 8. 模型 B：行情/信号模型

### 8.1 模型定位

信号模型负责判断：

```text
现在值不值得买；
应该低吸、追涨、等待还是减仓；
信号强弱如何；
最终仓位应该打几折。
```

信号模型依赖 `stock_market_signal`。

---

### 8.2 信号置信系数

建议使用 `signal_confidence`，范围为 0-1。

如果没有外部信号表，可以默认：

```python
signal_confidence = 0.5
```

含义：

| signal_confidence | 含义 |
|---|---|
| 0 | 完全不建议买入 |
| 0.2 | 信号较弱 |
| 0.5 | 中性 |
| 0.8 | 信号较强 |
| 1.0 | 信号极强 |

---

### 8.3 根据 timing_signal 调整置信系数

```python
if timing_signal == "买入":
    signal_multiplier = signal_confidence
elif timing_signal == "等待":
    signal_multiplier = min(signal_confidence, 0.3)
elif timing_signal == "减仓":
    signal_multiplier = 0
elif timing_signal == "止损":
    signal_multiplier = 0
else:
    signal_multiplier = 0.5
```

---

### 8.4 用户交易偏好约束

#### 不允许追涨

如果：

```python
allow_chasing is False
```

且出现以下情况之一：

```python
price_change_pct_5d > 0.08
or distance_to_ma20_pct > 0.10
or timing_signal == "追涨"
```

则：

```python
signal_multiplier = min(signal_multiplier, 0.3)
execution_style = "等待回调 / 回调低吸"
```

#### 不允许抄底

如果：

```python
allow_bottom_fishing is False
```

且出现以下情况之一：

```python
drawdown_60d_pct < -0.20
or timing_signal == "左侧低吸"
```

则：

```python
signal_multiplier = min(signal_multiplier, 0.3)
execution_style = "右侧确认后介入"
```

#### 不允许高波动

如果：

```python
allow_high_volatility is False
```

且：

```python
volatility_20d > 高波动阈值
or risk_score >= 80
```

则：

```python
signal_multiplier = min(signal_multiplier, 0.2)
```

如果该股票同时属于禁止品类，则应直接拒绝。

---

## 9. 模型 C：策略融合模型

### 9.1 核心思想

最终建议金额由仓位模型和信号模型共同决定：

```python
final_suggested_amount = max_allowed_amount * signal_multiplier
```

最终建议仓位：

```python
final_suggested_position_pct = final_suggested_amount / total_assets
```

如果 `final_suggested_amount <= 0`，则建议观察或不操作。

---

### 9.2 买入 / 加仓逻辑

当 `intent_type in ["买入", "加仓"]` 时：

1. 先执行硬性风控；
2. 如果风控不通过，直接返回不操作、观察或减仓；
3. 如果风控通过，计算 `max_allowed_amount`；
4. 使用信号模型计算 `signal_multiplier`；
5. 得到 `final_suggested_amount`；
6. 根据金额和置信度生成动作。

动作建议：

```python
if final_suggested_amount <= 0:
    action = "观察"
elif signal_multiplier < 0.3:
    action = "观察 / 极小仓位试探"
elif signal_multiplier < 0.6:
    action = "小仓位试探"
else:
    action = "分批买入" if intent_type == "买入" else "小幅加仓"
```

---

### 9.3 减仓逻辑

当 `intent_type == "减仓"` 时，应优先支持用户降低风险。

可根据超限程度计算建议减仓金额：

```python
excess_stock_pct = max(
    current_stock_position_pct - single_stock_position_limit_pct,
    0,
)

excess_industry_pct = max(
    current_industry_position_pct - industry_concentration_limit_pct,
    0,
)

excess_total_pct = max(
    total_position_pct - total_position_limit_pct,
    0,
)

reduce_position_pct = max(
    excess_stock_pct,
    excess_industry_pct,
    excess_total_pct,
)

suggested_amount = reduce_position_pct * total_assets
suggested_position_pct = -reduce_position_pct
```

如果没有超限，但用户主动请求减仓，可给出保守建议：

```python
suggested_position_pct = -min(current_stock_position_pct * 0.25, 0.03)
suggested_amount = abs(suggested_position_pct) * total_assets
action = "小幅减仓"
```

---

### 9.4 观察逻辑

当 `intent_type == "观察"`：

```text
action = 观察
suggested_position_pct = 0
suggested_amount = 0
execution_style = 暂不交易，等待触发条件
```

---

### 9.5 诊股逻辑

当 `intent_type == "诊股"`：

重点判断：

```text
当前单股仓位是否超限；
当前行业集中度是否超限；
是否符合用户风险偏好；
信号是否恶化；
是否需要减仓或继续持有。
```

动作建议：

```text
持有观察 / 不加仓 / 分批减仓 / 调整仓位
```

---

## 10. suitability 分类

建议使用以下枚举值：

| suitability | 含义 |
|---|---|
| `不适合` | 命中黑名单、禁止品类、重大风险等 |
| `不适合新开仓` | 总仓位已满或无法开新仓 |
| `行业集中度偏高` | 行业仓位已接近或超过上限 |
| `仓位偏高` | 单股或总仓位偏高 |
| `观察` | 条件不足，暂不交易 |
| `小仓位试探` | 可买但信号一般或用户偏保守 |
| `适度配置` | 用户画像、仓位空间和信号较匹配 |
| `分批加仓` | 已持有且仍有空间，信号较好 |

---

## 11. action 分类

建议使用以下枚举值：

```text
不操作
观察
小幅买入
小仓位试探
分批买入
小幅加仓
不加仓
持有观察
小幅减仓
分批减仓
清仓规避
```

---

## 12. execution_style 生成规则

根据用户偏好和信号生成。

### 默认规则

```python
if investment_horizon == "短期":
    execution_style = "突破确认后分批买入" if allow_chasing else "等待回调后再考虑"
elif investment_horizon == "中期":
    execution_style = "分批低吸 / 回调确认后买入"
elif investment_horizon == "长期":
    execution_style = "分批建仓 / 定投式配置"
else:
    execution_style = "分批执行"
```

### 特殊约束覆盖

```python
if not allow_chasing and stock_is_extended:
    execution_style = "等待回调，避免追高"

if not allow_bottom_fishing and stock_is_falling:
    execution_style = "等待右侧确认后再考虑"

if action in ["减仓", "分批减仓", "小幅减仓"]:
    execution_style = "逢高分批减仓"
```

---

## 13. confidence_level 生成规则

建议根据规则命中情况和信号完整度生成。

```python
if hard_rule_triggered:
    confidence_level = "高"
elif stock_market_signal is None:
    confidence_level = "中"
elif signal_confidence >= 0.7:
    confidence_level = "高"
elif signal_confidence >= 0.4:
    confidence_level = "中"
else:
    confidence_level = "低"
```

说明：

- 风控拒绝类建议置信度通常为高，因为规则确定；
- 买入类建议置信度不宜轻易给高；
- 如果缺少行情信号表，买入建议最高给中等置信度。

---

## 14. 输出 JSON 示例

### 14.1 小仓位试探

```json
{
  "suitability": "小仓位试探",
  "action": "小幅买入",
  "suggested_position_pct": 0.03,
  "suggested_amount": 30000,
  "execution_style": "分批低吸",
  "core_reason_1": "当前账户总仓位仍低于用户设定上限，具备新增仓位空间",
  "core_reason_2": "目标股票当前未超过单股仓位上限",
  "core_reason_3": "所属行业集中度未触及用户限制",
  "key_risk_1": "若买入后市场波动扩大，可能接近用户可接受最大回撤",
  "key_risk_2": "若同行业已有持仓继续上涨，行业集中度可能被动升高",
  "add_position_condition": "回调企稳且总仓位仍低于上限时，可继续小幅加仓",
  "reduce_position_condition": "单股仓位超过上限、跌破风控位或账户回撤接近用户阈值时减仓",
  "confidence_level": "中"
}
```

### 14.2 不适合加仓

```json
{
  "suitability": "不适合加仓",
  "action": "观察",
  "suggested_position_pct": 0,
  "suggested_amount": 0,
  "execution_style": "暂不交易",
  "core_reason_1": "当前目标股票仓位已接近或达到用户设定的单股仓位上限",
  "core_reason_2": "继续加仓会降低组合分散度",
  "core_reason_3": "当前操作不符合用户的风险控制要求",
  "key_risk_1": "单股集中度过高可能放大账户波动",
  "key_risk_2": "若标的出现回撤，账户整体回撤可能超过用户承受范围",
  "add_position_condition": "仅当总资产增长、单股仓位被动下降或用户提高仓位上限后再考虑",
  "reduce_position_condition": "若单股仓位继续超过限制，应分批降低至上限以内",
  "confidence_level": "高"
}
```

### 14.3 分批减仓

```json
{
  "suitability": "仓位偏高",
  "action": "分批减仓",
  "suggested_position_pct": -0.04,
  "suggested_amount": 40000,
  "execution_style": "逢高分批减仓",
  "core_reason_1": "当前单股仓位超过用户设定上限",
  "core_reason_2": "该行业持仓集中度偏高",
  "core_reason_3": "降低仓位有助于控制账户最大回撤",
  "key_risk_1": "若一次性减仓，可能错过短期反弹",
  "key_risk_2": "若不减仓，账户波动将继续集中于单一标的或行业",
  "add_position_condition": "暂不建议加仓，除非仓位降至限制以内且风险重新匹配",
  "reduce_position_condition": "若反弹但仓位仍超限，可继续分批降仓",
  "confidence_level": "高"
}
```

---

## 15. 推荐代码模块划分

Codex 可按以下模块生成代码。

```text
app/
  strategy/
    __init__.py
    models.py                 # Pydantic 数据模型
    enums.py                  # 枚举定义
    risk_rules.py             # 硬性风控规则
    position_model.py         # 仓位模型
    signal_model.py           # 行情信号模型
    strategy_engine.py        # 策略融合主引擎
    report_builder.py         # 报告字段生成
    reason_codes.py           # 原因码和风险码
    tests/
      test_position_model.py
      test_risk_rules.py
      test_strategy_engine.py
```

---

## 16. 推荐核心函数

### 16.1 主入口

```python
def generate_strategy_advice(
    user_profile: UserProfile,
    account_snapshot: AccountSnapshot,
    holdings: list[Holding],
    analysis_task: AnalysisTask,
    stock_signal: StockMarketSignal | None = None,
) -> StrategyAdvice:
    """
    根据用户画像、账户状态、持仓、任务和股票信号生成投资建议。
    """
```

---

### 16.2 风控检查

```python
def check_hard_risk_rules(
    user_profile: UserProfile,
    account_snapshot: AccountSnapshot,
    holdings: list[Holding],
    analysis_task: AnalysisTask,
    stock_signal: StockMarketSignal | None,
) -> RiskRuleResult | None:
    """
    如果命中硬性拒绝规则，返回 RiskRuleResult；
    如果未命中，返回 None。
    """
```

---

### 16.3 仓位计算

```python
def calculate_position_capacity(
    user_profile: UserProfile,
    account_snapshot: AccountSnapshot,
    holdings: list[Holding],
    target_stock_code: str,
    target_industry: str | None,
) -> PositionCapacity:
    """
    计算总仓位空间、单股仓位空间、行业仓位空间、现金空间、最大允许买入金额。
    """
```

---

### 16.4 信号计算

```python
def calculate_signal_multiplier(
    user_profile: UserProfile,
    stock_signal: StockMarketSignal | None,
) -> SignalResult:
    """
    根据行情信号和用户偏好计算信号乘数。
    如果 stock_signal 缺失，则返回中性信号。
    """
```

---

### 16.5 策略融合

```python
def combine_position_and_signal(
    position_capacity: PositionCapacity,
    signal_result: SignalResult,
    analysis_task: AnalysisTask,
    account_snapshot: AccountSnapshot,
) -> RawAdvice:
    """
    将仓位模型和信号模型结果合成为初步建议。
    """
```

---

## 17. 推荐 Pydantic 模型

```python
from pydantic import BaseModel
from typing import Optional, List

class UserProfile(BaseModel):
    user_id: str
    risk_profile: str = "平衡"
    investment_horizon: str = "中期"
    max_drawdown_pct: float = 0.15
    single_stock_position_limit_pct: float = 0.10
    total_position_limit_pct: float = 0.80
    industry_concentration_limit_pct: float = 0.30
    max_single_trade_amount: float = 50000
    allow_chasing: bool = True
    allow_bottom_fishing: bool = False
    allow_high_volatility: bool = False
    forbidden_categories: List[str] = []
    blacklist_stocks: List[str] = []
    whitelist_stocks: List[str] = []

class AccountSnapshot(BaseModel):
    snapshot_id: str
    user_id: str
    total_assets: float
    available_cash: float
    stock_market_value: float
    total_position_pct: float
    can_open_new_position: Optional[bool] = None

class Holding(BaseModel):
    stock_code: str
    stock_name: Optional[str] = None
    quantity: Optional[float] = None
    cost_price: Optional[float] = None
    market_value: float = 0
    asset_position_pct: float = 0
    industry: Optional[str] = None

class AnalysisTask(BaseModel):
    task_id: str
    user_id: str
    stock_code: str
    stock_name: Optional[str] = None
    user_query: Optional[str] = None
    intent_type: str = "诊股"
    related_snapshot_id: Optional[str] = None

class StockMarketSignal(BaseModel):
    stock_code: str
    stock_name: Optional[str] = None
    trade_date: Optional[str] = None
    industry: Optional[str] = None
    current_price: Optional[float] = None
    price_change_pct_1d: Optional[float] = None
    price_change_pct_5d: Optional[float] = None
    price_change_pct_20d: Optional[float] = None
    ma5: Optional[float] = None
    ma20: Optional[float] = None
    ma60: Optional[float] = None
    distance_to_ma20_pct: Optional[float] = None
    volatility_20d: Optional[float] = None
    drawdown_60d_pct: Optional[float] = None
    volume_ratio: Optional[float] = None
    trend_score: Optional[float] = None
    timing_score: Optional[float] = None
    risk_score: Optional[float] = None
    signal_confidence: Optional[float] = None
    timing_signal: Optional[str] = None
    is_st: bool = False
    is_new_stock: bool = False
    has_major_risk: bool = False
    category_tags: List[str] = []

class StrategyAdvice(BaseModel):
    task_id: str
    user_id: str
    stock_code: str
    stock_name: Optional[str] = None
    suitability: str
    action: str
    suggested_position_pct: float
    suggested_amount: float
    execution_style: str
    core_reason_1: str
    core_reason_2: str
    core_reason_3: str
    key_risk_1: str
    key_risk_2: str
    add_position_condition: str
    reduce_position_condition: str
    full_report: str
    confidence_level: str
    advice_status: str = "已生成"
```

注意：实际代码中不要使用可变对象作为默认值，建议使用 `Field(default_factory=list)`。

---

## 18. 测试用例要求

至少覆盖以下场景：

1. 黑名单股票：直接不操作；
2. ST 股票且用户禁止 ST：直接不操作；
3. 总仓位已满：买入请求返回观察；
4. 单股仓位已超限：加仓请求返回不加仓或减仓；
5. 行业集中度已超限：同行业新买入返回观察；
6. 保守型用户：建议仓位明显低于激进型；
7. 不允许追涨：高涨幅股票降低信号乘数；
8. 不允许抄底：大幅回撤股票降低信号乘数；
9. 不允许高波动：高风险评分股票降低信号乘数；
10. 缺少行情信号：使用中性信号，买入置信度最高为中；
11. 减仓请求：根据超限比例计算负仓位建议；
12. 诊股请求：输出持有观察、不加仓或减仓。

---

## 19. 重要边界条件

代码必须处理：

```text
空持仓；
缺失行业；
缺失行情信号；
用户字段为空；
账户总资产为 0；
可用现金不足；
股票代码格式不同，例如 sh.600519、600519；
黑名单和禁止品类可能是字符串、数组或空值；
仓位字段可能为 None；
用户意图不在枚举内。
```

建议对股票代码做标准化：

```python
def normalize_stock_code(code: str) -> str:
    """
    将 sh.600519、SH600519、600519 等格式标准化为 600519。
    """
```

---

## 20. 投资建议合规提示

生成的 `full_report` 中应包含风险提示：

```text
以上建议基于用户画像、账户仓位和当前可用数据生成，仅作为辅助决策参考，不构成确定性收益承诺。市场有风险，投资需谨慎。
```

---

## 21. 最终实现原则

1. LLM 只做意图识别和文本解释，不直接决定交易金额；
2. 所有买入、加仓、减仓金额必须由规则/数学模型计算；
3. 硬性风控规则优先级最高；
4. 缺少行情信号时，系统只能给“仓位约束型建议”，不能强行判断最佳买点；
5. 买入类建议默认谨慎，除非信号强且仓位空间充足；
6. 减仓类建议可以更果断，因为其本质是降低风险；
7. 所有输出必须可追溯、可审计、可复现；
8. 策略引擎输出结构化 JSON，再由 LLM 生成自然语言报告。
