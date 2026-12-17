---
name: ashare-quant-advisor
description: >-
  Use this skill when the user asks to analyze A-share stocks, diagnose held
  positions (持仓股体检/调仓建议), do post-market review (盘后复盘), or optimize
  the quantitative trading strategies, chip/capital/sentiment pipelines, and
  LLM multi-role prompts in this project.
---

# A-Share Quant & Multi-Role Portfolio Advisor

This skill combines core methodologies from open-source A-share quantitative & multi-agent systems (`daily_stock_analysis` BIAS/stop-loss decision dashboard, `TradingAgents-CN` multi-role bull/bear debate, and `easy-stock` portfolio risk inspection).

## Workflow

1. **Fetch Live Multi-Source Market & Sentiment Data**
   Run the diagnostic helper script to collect real-time quotes, forward-adjusted daily/weekly K-lines, chip distribution (`筹码分布`), main-force capital flow (`主力资金`), industry sector linkage (`板块联动`), Dragon-Tiger list (`龙虎榜`), and recent news/announcements:
   - Single or multiple stocks:
     `python .agents/skills/ashare-quant-advisor/scripts/diagnose_stock.py --codes sh600519,sz000001`
   - Held positions (with cost & shares):
     `python .agents/skills/ashare-quant-advisor/scripts/diagnose_stock.py --positions "[{\"code\":\"sh600519\",\"cost\":1500,\"shares\":100}]"`

2. **Apply Multi-Factor Quant & Risk Rules**
   Evaluate every target strictly against the 100-point scoring matrix, BIAS anti-chasing rule, ATR(14) stop-loss levels, and position cost-zone rules documented in [quant_methodology.md](./references/quant_methodology.md).
   - Never guess price levels without anchoring them to `MA20`, `BOLL`, 20-day support/resistance, `ATR(14)`, or chip average cost (`筹码平均成本`).
   - Flag high chasing risk immediately whenever `BIAS5 > 5%` (or `> 7.5%` in strong bull trends with score >= 70).

3. **Run Multi-Role Council Synthesis (`TradingAgents-CN` Pattern)**
   Structure analysis into 5 distinct perspectives before giving the final action plan:
   - **技术分析师**：日/周趋势共振、均线系统、MACD/KDJ/RSI/BOLL、乖离率与关键支撑压力位。
   - **资金与筹码分析师**：主力/超大单净流入、量比与量价配合、筹码获利盘比例与 90% 集中度、龙虎榜与所属板块联动强弱。
   - **舆情与基本面分析师**：最新个股新闻、公司公告催化剂/雷点、动态 PE/PB 估值安全边际。
   - **多空博弈（Bull vs Bear）**：明确列出最强看多逻辑与最大看空隐患，拒绝模棱两可。
   - **持仓风控官（CRO）**：结合用户持仓成本、浮盈亏比例与单票仓位占比，给出具体动作（建仓/持有/移动止盈/高抛低吸做T/减仓/破位止损）及量化触发价位。

4. **Modifying the Dashboard Codebase**
   When updating the project's built-in engine:
   - Backend intelligence & `akshare` integration live in `start.py` (`/api/intel` and `/api/ai/analyze`), which must degrade gracefully to stdlib HTTP calls if `akshare` times out or is unavailable.
   - Frontend local quant scoring, multi-role council, individual Decision Dashboard, and Portfolio Health Check live in `index.html`. Ensure all external/LLM strings inserted into DOM are sanitized with `esc()`.
