---
description: 自选股多图对比 · 多因子量化 · 多角色大模型投研看板的架构约束、数据源协议与修改规范
---

# Repository Guidelines

## Project Overview

轻量、零前端构建的 A 股看板：单文件前端 `index.html`（原生 JS + 本地 `echarts.min.js`）+ 纯 Python 标准库后端 `start.py`（可选 `akshare` 增强）。核心能力：自选/持仓多图同屏对比、分时与前复权 K 线、6 维多因子量化引擎、持仓当日/累计盈亏、多角色 LLM 投研决策、持仓组合体检、通用大模型代理。

数据全部来自公开免费接口：腾讯行情（GBK）、东方财富资金/公告/金价、新浪贵金属、AKShare 新闻（可选）。

## Architecture & Data Flow

```
浏览器 ──直连(fetch)──> 腾讯 qt.gtimg.cn(行情 GBK) / smartbox(搜索 JSONP)
                       / ifzq+web.ifzq(分时/K线 UTF-8 JSON)
                       / 东财 push2(资金/金价 CORS) / 东财公告(CORS)
浏览器 ──同源──> start.py
        GET  /api/gold   → 新浪 hq.sinajs.cn (GBK, 需 Referer 由后端代理)
        GET  /api/status → akshare 状态 + 环境变量 LLM 是否配置
        GET  /api/intel  → 6 线程池并行聚合: 腾讯盘口/基准/估值、东财资金/板块、
                            腾讯前复权日K→筹码分布(calc_cyq_from_klines)、龙虎榜、
                            AKShare 新闻(回退东财搜索 JSONP)、公司公告 → 情绪打分 → 45s 缓存
        POST /api/ai/analyze → call_llm(OpenAI 兼容/DeepSeek/通义/Kimi/硅基/Gemini/Ollama)
```

- **前端状态**：全局变量 + 直接 DOM 操作 + ECharts 实例缓存 `cards{}`。无框架、无模块、无构建。
- **刷新节奏**：行情 5s、分时 30s、K线 2min、金价 5s；多卡片请求经 `enqueue(fn)` 串行队列（间隔 700ms）防限流。
- **后端降级**：`akshare` 导入失败 `HAS_AKSHARE=False`，新闻回退东财搜索；任一聚合子源失败静默取默认值，绝不崩溃。

## Key Directories

```text
.
├── index.html          # 单文件前端（多图、量化引擎、决策仪表盘、组合体检、AI 配置）
├── start.py            # 后端（静态托管 + /api/gold + /api/intel + /api/ai/analyze）
├── 启动自选股.bat       # Windows 一键启动（查 Python、清理 8000 端口旧进程、跑 start.py）
├── echarts.min.js      # 本地离线 ECharts（勿改、勿替换为 CDN）
├── .agents/skills/ashare-quant-advisor/   # A 股量化投研技能包
│   ├── SKILL.md                             # 技能元数据 + 4 步工作流
│   ├── scripts/diagnose_stock.py            # CLI 诊断（拉行情 + 算指标 + 持仓盈亏）
│   └── references/quant_methodology.md      # 评分矩阵、ATR 价位公式、持仓操作规则
├── README.md           # 用户向说明
└── AGENTS.md           # 本文件
```

## Development Commands

```bash
# 启动（默认 127.0.0.1:8000，自动开浏览器）
python start.py
NO_BROWSER=1 python start.py        # 不自动弹窗
PORT=9000 python start.py           # 换端口（bat 仍检查 8000）

# 安装可选增强
python -m pip install --user akshare

# 命令行诊断（无浏览器快速验证数据链路 + 指标）
python .agents/skills/ashare-quant-advisor/scripts/diagnose_stock.py --codes sh600519,sz000001
python .agents/skills/ashare-quant-advisor/scripts/diagnose_stock.py --positions '[{"code":"sh600519","cost":1500,"shares":100}]'
```

无 build / test / lint 脚本。改动后验证方式：`python -m py_compile start.py`；前端 JS 语法可用提取 `<script>` 后 `node --check`；运行时验证 `curl http://127.0.0.1:8000/api/status`、`/api/gold`、`/api/intel?code=sh600519&name=贵州茅台`。

## Code Conventions & Common Patterns

- **前端风格**：`'use strict'` + ES5（`var`、函数声明），无模块化；用 `/* ===== 区块名 ===== */` 注释分隔逻辑段。
- **涨跌配色**：严格 A 股红涨绿跌。CSS 变量 `--up:#e64545` / `--down:#1aad6d`，JS 常量 `UP` / `DOWN`；涨跌类名 `up` / `down`。
- **GBK 解码**：腾讯 `qt.gtimg.cn`、新浪 `hq.sinajs.cn` 必须 `resp.arrayBuffer()` + `new TextDecoder('gbk').decode(buf)`，禁止直接 `resp.text()`。
- **XSS 防护**：任何外部字段（股票名、新闻标题/摘要、公告、龙虎榜、LLM 返回）拼 `innerHTML` 前必须过 `esc()`；LLM Markdown 走 `renderSafeMarkdown()`（先完整 `esc()` 再解析标签）。严禁直接拼接原始 HTML。
- **防限流**：多卡片分时/K线刷新必须经 `enqueue(fn)` 串行队列；筹码分布优先腾讯前复权日K本地算 `calc_cyq_from_klines()`，避免高频请求东财 `push2his`。
- **搜索**：`smartbox.gtimg.cn/s3/` 用 `<script>` 动态注入读 `window.v_hint`，以 `searchSeq` / `posSearchSeq` 丢弃过期回调。
- **异步/错误**：`fetch` + `async/await`；瞬时错误静默 catch 并保持 `--` 占位，不弹错误、不崩溃。后端单源失败同样静默降级。
- **状态持久化**：`localStorage` 键向后兼容，勿改名：`watchlist_v1`（自选）、`watchlist_v1_open`（打开卡片顺序）、`positions_v1`（持仓 `[{code,code6,name,cost,shares}]`）、`llm_config_v1`（模型配置+风控风格）。
- **图表自适应**：`.chart-card` 开 `resize: both`，`.cc-chart` 用 `ResizeObserver` 触发 `chart.resize()`；改布局保留 `min-height: 0`。
- **后端并发**：`ThreadingHTTPServer`；`fetch_stock_intel` 用 `ThreadPoolExecutor(6)` + `future.result(timeout=6.5)`；`_INTEL_CACHE` 45s TTL + `_CACHE_LOCK`。

## Important Files

**`index.html`**（约 2500 行，单 `<script>`，按行号锚点定位）：

| 行号 | 区块 |
|---|---|
| 388 | 常量 + `esc()`/格式化工具 |
| 409 | 状态（favorites/positions/quotes/klineCache/minuteCache/openCodes） |
| 459 / 516 / 573 / 616 | 搜索 smartbox / 行情 refreshQuotes·parseQuote / 分时 loadMinute / K线 loadKline |
| 679 / 887 | 图表构建 buildMinuteOption·buildKOption / 卡片管理 createCard·setPeriod·renderCard |
| 1127 | 持仓管理 posTotals·renderPositions·addPosition |
| 1303 / 1575 | 量化常量 / `evaluateStockQuant()` 6 维评分引擎 |
| 1887 / 2082 | 决策仪表盘 UI / LLM 提示词与调用 |
| 2157 / 2306 | 组合体检弹窗 / 通用 AI 配置面板 |
| 2398 / 2411 / 2468 | 串行队列 enqueue / 黄金行情 / 轮询与启动 |

**`start.py`**（约 747 行）：`fetch_gold`(70) / `calc_cyq_from_klines`(112) / `analyze_text_sentiment`(187) / `_fetch_*` 系列(234–432) / `fetch_stock_intel`(434) / `call_llm`(544) / `Handler` 路由(656–731)。

**技能包**：`SKILL.md` 定义触发场景（A 股分析、持仓体检、盘后复盘、量化策略优化）；`references/quant_methodology.md` 是量化规则唯一权威来源（评分矩阵、ATR 关键价位、持仓 4 档操作规则、集中度阈值），改引擎必须同步这里。

## Runtime/Tooling Preferences

- **运行时**：Python 3.9+（仅标准库 + 可选 `akshare`）；浏览器访问 `http://127.0.0.1:8000/`。
- **零前端构建**：禁止引入 Node.js/npm/Vite/Webpack/前端框架，除非用户明确要求。
- **无包管理器**：无 `requirements.txt` / `package.json`；唯一可选依赖 `akshare` 在 README 声明，缺失自动降级。
- 大模型密钥可用环境变量 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` 预置，或前端 `llm_config_v1` 配置。

## Testing & QA

- 无测试框架、无 lint、无 CI。**改动后的验证以手动为准**：`py_compile` 后端、`node --check` 前端 JS、`curl` 各 `/api/*`、浏览器实际点选关键路径（添加自选/持仓、切分时与日K、开决策/建议面板）。
- 量化引擎与价位计算的正确性以 `diagnose_stock.py` 输出与 `quant_methodology.md` 公式为准；新增/改动指标需同时验证 `evaluateStockQuant`（前端）与 `fetch_stock_intel`（后端）两处。
- 外部接口字段索引（腾讯 `~` 分隔行情、K线 `[日期,开,收,高,低,量]`、东财期货价格 ×100）已在 `parseQuote` / `parseKRow` 固化，改动前先核对实际返回。
