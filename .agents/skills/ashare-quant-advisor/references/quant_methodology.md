# A-Share Multi-Factor Quant & Position Risk Methodology

## 1. Six-Dimension Quant Scoring Matrix (0–100 pts)

| Dimension | Max Pts | Core Signals & Scoring Rules |
| :--- | :---: | :--- |
| **1. 趋势与多周期共振** | 25 | 日线 `MA5 > MA10 > MA20 > MA60` 多头排列 (+12)；收盘站上 `MA20` 且 `MA20` 斜率向上 (+6)；周线收盘站上周 `MA10/MA20` 且周 MACD 多头实现**日周共振** (+7)。空头排列则反向扣分。 |
| **2. 动能与摆动指标** | 20 | `MACD` DIF>DEA (+6)、零轴上方金叉/柱体放大 (+4)；`KDJ(9,3,3)` 低位金叉 (+5) / 高位死叉 (0)；`RSI(14)` 处于 `45~68` 健康强势区 (+5)，`<30` 超卖博反弹 (+4)，`>75` 过热警惕回调 (+1)。 |
| **3. 波动率与乖离风控** | 15 | `BOLL(20,2)` 中轨上方温和开口 (+8)，突破上轨但乖离过大降分；**`BIAS5` 防追高规则**：`BIAS5 <= 3%` 安全 (+7)；`BIAS5 > 5%`（强势多头放宽至 `7.5%`）触发追高警报 (0~2 分)。 |
| **4. 量价、主力资金与板块** | 20 | 量价齐升/缩量回踩支撑 (+7)，放量滞涨/放量破位 (0~2)；当日主力资金净流入为正且净占比 `> 3%` (+8)；所属行业板块当日飘红且个股强于板块超额收益 (+5)。 |
| **5. 筹码分布与龙虎榜** | 10 | 筹码获利比例 `50%~88%` 且 90% 筹码集中度 `< 15%`（单峰密集突破）(+7)；获利比例 `< 10%` 极度超跌或 `> 95%` 获利盘兑现压力需提示；近期龙虎榜机构/北向净买入 (+3)，纯游资出货净卖出 (0)。 |
| **6. 舆情公告与估值** | 10 | 近期公告与新闻正面催化（回购/增持/预增/中标/突破）vs 负面风险（减持/立案/亏损/质押/解禁）情绪汇总 (0~6)；动态 `PE > 0` 且处于合理区间、`PB` 未极端高估 (+4)。 |

### Decision Grade Mapping
- **75 – 100**：`积极看多 / 顺势持有`（趋势、资金、筹码共振，严守移动止盈）
- **60 – 74**：`偏多关注 / 逢低吸纳`（结构占优，等待回踩均线或分时均价线介入，不追高）
- **42 – 59**：`震荡观望 / 区间做T`（多空拉锯，控仓高抛低吸，等待方向突破）
- **28 – 41**：`偏空谨慎 / 逢高减仓`（趋势走弱或资金持续流出，收缩防线）
- **0 – 27**：`强烈看空 / 严格风控`（均线空头+破位或重大利空，空仓观望 / 持仓执行止损纪律）

---

## 2. Key Price Level Calculation (`ATR(14)` + Support/Resistance + Chip Cost)

Given daily K-lines with `ATR14`, 20-day High `H20`, 20-day Low `L20`, `MA10`, `MA20`, and optional Chip Average Cost `ChipAvg`:

1. **狙击 / 回踩吸纳位 (`Sniper / Entry`)**：
   - Uptrend: `max(L20, min(MA10, MA20))` or `Close - 0.8 * ATR14`
   - Sideways/Oversold: `max(L20, BOLL_LOWER)`
2. **严格止损位 (`Stop Loss`)**：
   - Technical floor: `min(MA20, Close - 2.0 * ATR14)` (clamped above `L20 * 0.97` if near support, or trailing chandelier stop `H10 - 2.5 * ATR14` when in strong uptrend).
   - If held in profit (`pnlPct > 12%`), raise dynamic stop-loss to `max(Cost * 1.02, TechnicalStop)` to prevent turning a winning trade into a loss.
3. **目标止盈 / 压力位 (`Target / Take Profit`)**：
   - Primary target: `max(H20, Close + 2.5 * ATR14)` (if breaking 20-day high, use `Close + 3.0 * ATR14`).
4. **盈亏比 (`Risk/Reward Ratio`)**：
   - `R:R = (Target - Close) / max(0.01, Close - StopLoss)`. Warn if `R:R < 1.2` for new entries.

---

## 3. Held Position (`持仓股`) Tailored Action Rules

When diagnosing a stock in `positions` (`cost`, `shares`, `pnlPct`, `weightPct` of total portfolio):

- **丰厚浮盈区（`pnlPct >= +15%`）**：利润垫充足。若趋势完好（评分 >= 60）则以 `MA10` 或 `最高价 - 2.5*ATR` 设移动止盈让利润奔跑；若出现高位放量滞涨、`BIAS5 > 7%` 或顶背离，建议分批止盈 1/3~1/2 锁定胜果。
- **保本微利区（`-3% <= pnlPct < +15%`）**：重点把成本线设作防守参考。评分 >= 60 持股待涨；评分 42~59 利用日内 `±1.5*ATR` 波动结合分时均价线做正 T 降成本；跌破技术止损位果断减仓。
- **轻度被套区（`-10% <= pnlPct < -3%`）**：区分“缩量良性回踩”与“放量趋势破位”。一旦有效跌破 `MA20` 及筹码密集峰下沿且主力资金大幅流出，优先减仓截断亏损，**严禁在下跌通道中盲目补仓摊平**。
- **深度被套区（`pnlPct < -10%`）**：若基本面/公告恶化（立案、巨亏、退市风险）坚决换股；若仅随市场超跌（`RSI < 30`、筹码极度超跌）且企稳出现右侧底背离/金叉，仅允许用底仓 30% 以内机动资金做日内反 T 降本。
- **组合仓位集中度预警**：单只股票市值占总持仓 `> 40%` 或单一行业板块占比 `> 55%` 时，风控官必须发出仓位集中度过高提示。
