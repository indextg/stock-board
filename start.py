# -*- coding: utf-8 -*-
"""自选股看板本地服务端：静态托管 + 黄金代理 + A股多源量化/舆情聚合(AKShare增强) + 通用大模型代理。"""
import base64
import concurrent.futures
import datetime
import hashlib
import hmac
import http.server
import json
import os
import re
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

try:
    import akshare as ak
    HAS_AKSHARE = True
    AK_VERSION = getattr(ak, "__version__", "installed")
except Exception:
    ak = None
    HAS_AKSHARE = False
    AK_VERSION = ""

PORT = int(os.environ.get("PORT", "8000"))
if getattr(sys, "frozen", False):
    # PyInstaller 打包后：静态资源(index.html/echarts.min.js)在 _MEIPASS 解压目录
    _BASE = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    _APP_DIR = os.path.dirname(sys.executable)
else:
    _BASE = os.path.dirname(os.path.abspath(__file__))
    _APP_DIR = _BASE
os.chdir(_BASE)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

# —— 同花顺官方金融数据（可选增强，需 API Key）——
HITHINK_BASE = "https://fuyao.aicubes.cn/api"


def _load_hithink_key():
    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if key:
        return key
    try:
        kf = os.path.join(_APP_DIR, "hx_key.txt")
        if os.path.exists(kf):
            with open(kf, "r", encoding="utf-8") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


HITHINK_API_KEY = _load_hithink_key()


def fetch_hithink(subpath, query=""):
    """转发同花顺官方接口，返回 JSON dict；未配置 Key 或出错时返回带 code 的 dict。"""
    if not HITHINK_API_KEY:
        return {"code": -1, "message": "同花顺 API Key 未配置", "data": None}
    url = HITHINK_BASE + subpath
    if query:
        url += "?" + query
    req = urllib.request.Request(url, headers={
        "X-api-key": HITHINK_API_KEY,
        "User-Agent": UA,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return {"code": e.code, "message": str(e.reason), "data": None}
    except Exception as e:
        return {"code": -1, "message": str(e), "data": None}

_CACHE_LOCK = threading.Lock()
_INTEL_CACHE = {}  # code -> (expire_ts, data)


def _cache_get(code):
    now = time.time()
    with _CACHE_LOCK:
        entry = _INTEL_CACHE.get(code)
        if entry and entry[0] > now:
            return entry[1]
    return None


def _cache_set(code, data, ttl=45):
    with _CACHE_LOCK:
        _INTEL_CACHE[code] = (time.time() + ttl, data)


def normalize_code(raw):
    s = str(raw or "").strip().lower()
    if re.match(r"^(sh|sz|bj)\d{6}$", s):
        return s
    m = re.search(r"(\d{6})", s)
    c6 = m.group(1) if m else "600519"
    if c6.startswith(("5", "6")):
        return "sh" + c6
    if c6.startswith(("0", "1", "3")):
        return "sz" + c6
    return "bj" + c6


def _safe_float(v, default=None):
    try:
        f = float(v)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


# ===== 1. 贵金属行情代理 =====
def fetch_gold():
    """请求新浪贵金属行情（需 Referer，浏览器无法直接带，故由后端代理）。"""
    url = "https://hq.sinajs.cn/list=hf_XAU,nf_AU0"
    req = urllib.request.Request(url, headers={
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": UA,
    })
    raw = urllib.request.urlopen(req, timeout=8).read().decode("gbk", "replace")
    out = {}
    for line in raw.splitlines():
        m = re.search(r'var hq_str_(\w+)="(.*?)";', line)
        if not m:
            continue
        code, val = m.group(1), m.group(2)
        f = val.split(",")
        try:
            if code == "hf_XAU":        # 伦敦金现货
                price = float(f[0])
                prev = float(f[7]) if len(f) > 7 and float(f[7]) > 0 else float(f[1])
                if price > 0 and prev > 0:
                    out["intl"] = {
                        "name": "现货黄金", "price": price,
                        "change": round(price - prev, 2),
                        "pct": round((price - prev) / prev * 100, 2),
                        "unit": "美元/盎司",
                    }
            elif code == "nf_AU0":      # 沪金主力（黄金连续）
                price = float(f[8]) if len(f) > 8 and float(f[8]) > 0 else float(f[2])
                prev = float(f[10]) if len(f) > 10 and float(f[10]) > 0 else float(f[5])
                if price > 0 and prev > 0:
                    out["domestic"] = {
                        "name": "国内金价", "price": price,
                        "change": round(price - prev, 2),
                        "pct": round((price - prev) / prev * 100, 2),
                        "unit": "元/克",
                    }
        except (ValueError, IndexError, ZeroDivisionError):
            continue
    return out


# ===== 2. 筹码分布算法（1:1 复刻东财/AKShare 三角分布衰减模型，基于前复权日K，免 push2his 限流） =====
def calc_cyq_from_klines(klines, float_shares=None):
    """计算筹码分布指标：获利比例、平均成本、90%/70%筹码成本区间与集中度。"""
    if not klines or len(klines) < 20:
        return None
    window = klines[-150:]
    factor = 150
    min_p = min(r["l"] for r in window)
    max_p = max(r["h"] for r in window)
    if max_p <= 0 or max_p < min_p:
        return None
    accuracy = max(0.01, (max_p - min_p) / (factor - 1))
    xdata = [0.0] * factor

    for r in window:
        o, c, h, l, v = r["o"], r["c"], r["h"], r["l"], r["v"]
        avg = (o + c + h + l) / 4.0
        if float_shares and float_shares > 0:
            tr = min(1.0, max(0.001, (v * 100.0) / float_shares))
        else:
            tr = 0.02
        h_idx = max(0, min(factor - 1, int((h - min_p) // accuracy)))
        l_idx = max(0, min(factor - 1, int(-(-(l - min_p) // accuracy))))
        for n in range(factor):
            xdata[n] *= (1.0 - tr)
        if abs(h - l) < 1e-6:
            g_idx = max(0, min(factor - 1, int((avg - min_p) // accuracy)))
            xdata[g_idx] += (factor - 1) * tr / 2.0
        else:
            g0 = 2.0 / (h - l)
            for j in range(l_idx, h_idx + 1):
                cur = min_p + accuracy * j
                if cur <= avg:
                    w = 1.0 if abs(avg - l) < 1e-8 else (cur - l) / (avg - l)
                else:
                    w = 1.0 if abs(h - avg) < 1e-8 else (h - cur) / (h - avg)
                xdata[j] += max(0.0, w) * g0 * tr

    total_chips = sum(xdata)
    if total_chips <= 0:
        return None

    cur_price = window[-1]["c"]
    below = sum(xdata[i] for i in range(factor) if cur_price >= min_p + i * accuracy)
    benefit_part = below / total_chips

    def cost_at(target_chip):
        acc = 0.0
        for i in range(factor):
            x = xdata[i]
            if acc + x > target_chip:
                ratio = 0.0 if x <= 0 else (target_chip - acc) / x
                return min_p + (i + ratio) * accuracy
            acc += x
        return min_p + (factor - 1) * accuracy

    def pct_band(pct):
        p_low = cost_at(total_chips * (1.0 - pct) / 2.0)
        p_high = cost_at(total_chips * (1.0 + pct) / 2.0)
        conc = 0.0 if (p_low + p_high) <= 0 else (p_high - p_low) / (p_low + p_high)
        return round(p_low, 2), round(p_high, 2), round(conc * 100, 2)

    avg_cost = round(cost_at(total_chips * 0.5), 2)
    c90_l, c90_h, conc90 = pct_band(0.90)
    c70_l, c70_h, conc70 = pct_band(0.70)
    return {
        "benefit_pct": round(benefit_part * 100, 1),
        "avg_cost": avg_cost,
        "cost_90": [c90_l, c90_h],
        "conc_90_pct": conc90,
        "cost_70": [c70_l, c70_h],
        "conc_70_pct": conc70,
    }


# ===== 3. 多源量化与舆情采集 =====
POS_LEXICON = {
    "回购": 18, "增持": 18, "预增": 20, "扭亏": 20, "大幅增长": 18, "超预期": 18,
    "中标": 15, "重大合同": 16, "分红": 12, "派息": 10, "获批": 14, "突破": 10,
    "新高": 12, "机构买入": 15, "净买入": 12, "龙头": 8, "利好": 14, "满产": 12,
    "涨停": 12, "提价": 12, "扩产": 8, "纳入": 10, "战略合作": 10,
}
NEG_LEXICON = {
    "减持": -20, "立案": -30, "调查": -22, "处罚": -22, "警示函": -20, "退市": -35,
    "亏损": -20, "预亏": -22, "大幅下降": -18, "下滑": -12, "诉讼": -15, "仲裁": -12,
    "质押": -10, "冻结": -22, "违规": -22, "违约": -25, "解禁": -15, "计提": -15,
    "减值": -18, "跌停": -16, "下调": -12, "终止": -12, "利空": -16, "风险提示": -14,
}


def analyze_text_sentiment(news_list, ann_list):
    score = 0
    pos_hits, neg_hits = [], []
    texts = [n.get("title", "") + " " + n.get("summary", "") for n in news_list] + [
        a.get("title", "") for a in ann_list
    ]
    combined = "\n".join(texts)
    for w, pts in POS_LEXICON.items():
        cnt = combined.count(w)
        if cnt:
            score += pts * min(2, cnt)
            pos_hits.append(w)
    for w, pts in NEG_LEXICON.items():
        cnt = combined.count(w)
        if cnt:
            score += pts * min(2, cnt)
            neg_hits.append(w)
    score = max(-100, min(100, score))
    if score >= 20:
        label = "偏多催化"
    elif score <= -20:
        label = "偏空预警"
    else:
        label = "中性平稳"
    return {
        "score": score,
        "label": label,
        "catalysts": pos_hits[:6],
        "risks": neg_hits[:6],
    }


def _fetch_tx_snapshot(code):
    c6 = code[2:]
    bench = "sz399006" if c6.startswith("30") else ("sz399001" if code.startswith("sz") else "sh000001")
    url = f"https://qt.gtimg.cn/q={code},s_pk{code},{bench}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    raw = urllib.request.urlopen(req, timeout=5).read().decode("gbk", "replace")
    kv = {}
    for m in re.finditer(r'v_(\w+)="([^"]*)"', raw):
        kv[m.group(1)] = m.group(2)

    out = {"bench_code": bench}
    if bench in kv:
        bf = kv[bench].split("~")
        if len(bf) > 32:
            out["bench_name"] = bf[1]
            out["bench_pct"] = _safe_float(bf[32], 0.0)

    if code in kv:
        f = kv[code].split("~")
        if len(f) > 49:
            out.update({
                "name": f[1],
                "price": _safe_float(f[3]),
                "prev_close": _safe_float(f[4]),
                "outer_vol": _safe_float(f[7]),
                "inner_vol": _safe_float(f[8]),
                "pct": _safe_float(f[32], 0.0),
                "amount_wan": _safe_float(f[37], 0.0),
                "turnover_pct": _safe_float(f[38]),
                "pe_dynamic": _safe_float(f[39]),
                "float_cap_yi": _safe_float(f[44]),
                "total_cap_yi": _safe_float(f[45]),
                "pb": _safe_float(f[46]),
                "vol_ratio": _safe_float(f[49]),
            })
            if out.get("bench_pct") is not None and out.get("pct") is not None:
                out["alpha_pct"] = round(out["pct"] - out["bench_pct"], 2)

    pk_key = f"s_pk{code}"
    if pk_key in kv and kv[pk_key]:
        pf = kv[pk_key].split("~")
        if len(pf) >= 4:
            out["order_flow"] = {
                "big_buy_pct": round((_safe_float(pf[0], 0.0)) * 100, 1),
                "small_buy_pct": round((_safe_float(pf[1], 0.0)) * 100, 1),
                "big_sell_pct": round((_safe_float(pf[2], 0.0)) * 100, 1),
                "small_sell_pct": round((_safe_float(pf[3], 0.0)) * 100, 1),
            }
    return out


def _fetch_em_flow_and_sector(code):
    c6 = code[2:]
    mkt = "1" if code.startswith("sh") else "0"
    url = (
        "https://push2.eastmoney.com/api/qt/stock/get?"
        f"ut=fa5fd1943c7b386f172d6893dbfba10b&fltt=2&invt=2&secid={mkt}.{c6}"
        "&fields=f9,f10,f23,f37,f57,f58,f127,f128,f135,f136,f137,f184"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"})
    j = json.loads(urllib.request.urlopen(req, timeout=4.5).read().decode("utf-8"))
    d = j.get("data") or {}
    return {
        "industry": d.get("f127") if isinstance(d.get("f127"), str) and d.get("f127") != "-" else "",
        "concept_region": d.get("f128") if isinstance(d.get("f128"), str) and d.get("f128") != "-" else "",
        "main_inflow": _safe_float(d.get("f135")),
        "main_outflow": _safe_float(d.get("f136")),
        "main_net": _safe_float(d.get("f137")),
        "roe": _safe_float(d.get("f37")),
    }


def _fetch_tx_kline_for_cyq(code):
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,,,180,qfq"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    j = json.loads(urllib.request.urlopen(req, timeout=5.5).read().decode("utf-8"))
    kd = (j.get("data") or {}).get(code) or {}
    raw = kd.get("qfqday") or kd.get("day") or []
    rows = []
    for r in raw:
        if len(r) >= 6:
            rows.append({
                "date": r[0], "o": float(r[1]), "c": float(r[2]),
                "h": float(r[3]), "l": float(r[4]), "v": float(r[5]),
            })
    return rows


def _fetch_lhb(code6):
    flt = urllib.parse.quote(f'(SECURITY_CODE="{code6}")')
    url = (
        "https://datacenter-web.eastmoney.com/api/data/v1/get?"
        "sortColumns=TRADE_DATE&sortTypes=-1&pageSize=2&pageNumber=1&"
        "reportName=RPT_DAILYBILLBOARD_DETAILSNEW&"
        "columns=TRADE_DATE,EXPLAIN,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,CHANGE_RATE&"
        f"filter={flt}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
    j = json.loads(urllib.request.urlopen(req, timeout=4.5).read().decode("utf-8"))
    rows = ((j.get("result") or {}).get("data")) or []
    if not rows:
        return None
    top = rows[0]
    td = str(top.get("TRADE_DATE") or "")[:10]
    days_ago = 999
    if td:
        try:
            d0 = datetime.date.fromisoformat(td)
            days_ago = abs((datetime.date.today() - d0).days)
        except ValueError:
            pass
    return {
        "trade_date": td,
        "days_ago": days_ago,
        "is_recent": days_ago <= 60,
        "explain": top.get("EXPLAIN") or "",
        "net_amt": _safe_float(top.get("BILLBOARD_NET_AMT"), 0.0),
        "buy_amt": _safe_float(top.get("BILLBOARD_BUY_AMT"), 0.0),
        "sell_amt": _safe_float(top.get("BILLBOARD_SELL_AMT"), 0.0),
        "change_pct": _safe_float(top.get("CHANGE_RATE"), 0.0),
    }


def _fetch_lhb_seats(code6, trade_date):
    """龙虎榜席位明细：买入前5 + 卖出席位，各含买卖金额（东方财富 datacenter）。"""
    flt = urllib.parse.quote(f'(SECURITY_CODE="{code6}")(TRADE_DATE=\'{trade_date}\')')
    base = "https://datacenter-web.eastmoney.com/api/data/v1/get?"
    cols = "TRADE_DATE,OPERATEDEPT_NAME,BUY,SELL,NET"
    headers = {"User-Agent": UA, "Referer": "https://data.eastmoney.com/"}

    def _get(report, sortcol):
        url = base + f"sortColumns={sortcol}&sortTypes=-1&pageSize=10&pageNumber=1&reportName={report}&columns={cols}&filter={flt}"
        req = urllib.request.Request(url, headers=headers)
        j = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
        return ((j.get("result") or {}).get("data")) or []

    def _fmt(rows):
        out = []
        for r in rows:
            out.append({
                "name": r.get("OPERATEDEPT_NAME") or "",
                "buy": _safe_float(r.get("BUY"), 0.0),
                "sell": _safe_float(r.get("SELL"), 0.0),
                "net": _safe_float(r.get("NET"), 0.0),
            })
        return out

    try:
        buys = _get("RPT_BILLBOARD_DAILYDETAILSBUY", "BUY")
        sells = _get("RPT_BILLBOARD_DAILYDETAILSSELL", "SELL")
    except Exception:
        return None
    if not buys and not sells:
        return None
    return {"date": trade_date, "buy": _fmt(buys), "sell": _fmt(sells)}


def _fetch_lhb_hist(trade_date):
    """按日期查龙虎榜历史：股票榜 + 营业部榜（东方财富 datacenter，支持历史日期）。"""
    headers = {"User-Agent": UA, "Referer": "https://data.eastmoney.com/"}
    flt = urllib.parse.quote(f"(TRADE_DATE='{trade_date}')")
    base = "https://datacenter-web.eastmoney.com/api/data/v1/get?"

    def _get_all(report, cols, sort):
        rows = []
        page = 1
        while page <= 40:
            url = (base + f"sortColumns={sort}&sortTypes=-1&pageSize=500&pageNumber={page}"
                   f"&reportName={report}&columns={cols}&filter={flt}")
            try:
                req = urllib.request.Request(url, headers=headers)
                j = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
            except Exception:
                break
            result = j.get("result") or {}
            data = result.get("data") or []
            if not data:
                break
            rows.extend(data)
            if page >= (result.get("pages") or 1):
                break
            page += 1
        return rows

    # 1) 股票榜（按 SECURITY_CODE 去重聚合）
    stock_rows = _get_all(
        "RPT_DAILYBILLBOARD_DETAILSNEW",
        "SECURITY_CODE,SECURITY_NAME_ABBR,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,CHANGE_RATE,EXPLAIN",
        "BILLBOARD_NET_AMT")
    stock_map, name_map = {}, {}
    for r in stock_rows:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code:
            continue
        name_map[code] = r.get("SECURITY_NAME_ABBR") or ""
        agg = stock_map.get(code)
        if agg is None:
            agg = {"net": 0.0, "buy": 0.0, "sell": 0.0,
                   "change_pct": _safe_float(r.get("CHANGE_RATE"), 0.0), "reasons": []}
            stock_map[code] = agg
        agg["net"] += _safe_float(r.get("BILLBOARD_NET_AMT"), 0.0) or 0.0
        agg["buy"] += _safe_float(r.get("BILLBOARD_BUY_AMT"), 0.0) or 0.0
        agg["sell"] += _safe_float(r.get("BILLBOARD_SELL_AMT"), 0.0) or 0.0
        ex = (r.get("EXPLAIN") or "").strip()
        if ex and ex not in agg["reasons"]:
            agg["reasons"].append(ex)
    stocks = []
    for code, agg in stock_map.items():
        stocks.append({
            "code6": code, "name": name_map.get(code, ""),
            "change_pct": agg["change_pct"],
            "net": round(agg["net"], 2), "buy": round(agg["buy"], 2), "sell": round(agg["sell"], 2),
            "reason": "；".join(agg["reasons"][:2]),
        })
    stocks.sort(key=lambda x: x["net"], reverse=True)

    # 2) 营业部榜（按营业部聚合买卖净额）
    dept_cols = "SECURITY_CODE,OPERATEDEPT_NAME,BUY,SELL"
    buy_rows = _get_all("RPT_BILLBOARD_DAILYDETAILSBUY", dept_cols, "BUY")
    sell_rows = _get_all("RPT_BILLBOARD_DAILYDETAILSSELL", dept_cols, "SELL")
    dept_map = {}

    def _acc(rows, key):
        for r in rows:
            name = (r.get("OPERATEDEPT_NAME") or "").strip()
            code = str(r.get("SECURITY_CODE") or "").strip()
            if not name:
                continue
            amt = _safe_float(r.get(key), 0.0) or 0.0
            d = dept_map.get(name)
            if d is None:
                d = {"name": name, "BUY": 0.0, "SELL": 0.0, "sm": {}}
                dept_map[name] = d
            d[key] += amt
            if code:
                sc = d["sm"].get(code)
                if sc is None:
                    sc = {"BUY": 0.0, "SELL": 0.0}
                    d["sm"][code] = sc
                sc[key] += amt

    _acc(buy_rows, "BUY")
    _acc(sell_rows, "SELL")

    depts = []
    for name, d in dept_map.items():
        net = d["BUY"] - d["SELL"]
        if abs(net) < 1:
            continue
        st = []
        for code, sc in d["sm"].items():
            snet = sc["BUY"] - sc["SELL"]
            if abs(snet) < 1:
                continue
            st.append({"code6": code, "name": name_map.get(code, code), "net": round(snet, 2)})
        st.sort(key=lambda x: x["net"], reverse=True)
        depts.append({"name": name, "net": round(net, 2), "stocks": st[:15]})
    depts.sort(key=lambda x: x["net"], reverse=True)

    return {
        "date": trade_date,
        "stocks": stocks,
        "depts": depts[:50],
        "stock_count": len(stocks),
        "dept_count": len(depts),
    }


def _fetch_news(code6, name=""):
    # 优先使用 AKShare 的 stock_news_em
    if HAS_AKSHARE:
        try:
            df = ak.stock_news_em(symbol=code6)
            if df is not None and not df.empty:
                items = []
                for _, row in df.head(6).iterrows():
                    title = re.sub(r"<[^>]+>", "", str(row.get("新闻标题", "") or "")).strip()
                    summary = re.sub(r"<[^>]+>", "", str(row.get("新闻内容", "") or "")).strip()[:120]
                    if title:
                        items.append({
                            "title": title,
                            "summary": summary,
                            "date": str(row.get("发布时间", "") or "")[:16],
                            "source": str(row.get("文章来源", "") or ""),
                        })
                if items:
                    return items, "akshare"
        except Exception:
            pass

    # 标准库回退：东方财富搜索 JSONP
    kw = name or code6
    inner = {
        "uid": "", "keyword": kw, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {
            "searchScope": "default", "sort": "default",
            "pageIndex": 1, "pageSize": 6, "preTag": "", "postTag": "",
        }},
    }
    qs = urllib.parse.urlencode({"cb": "cb", "param": json.dumps(inner, separators=(",", ":"))})
    url = f"https://search-api-web.eastmoney.com/search/jsonp?{qs}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://so.eastmoney.com/"})
    text = urllib.request.urlopen(req, timeout=5).read().decode("utf-8", "replace")
    m = re.search(r"^[^(]+\((.*)\);?$", text.strip(), re.S)
    if not m:
        return [], "none"
    data = json.loads(m.group(1))
    arts = (data.get("result") or {}).get("cmsArticleWebOld") or []
    items = []
    for a in arts[:6]:
        title = re.sub(r"<[^>]+>", "", str(a.get("title") or "")).strip()
        summary = re.sub(r"<[^>]+>", "", str(a.get("content") or "")).strip()[:120]
        if title:
            items.append({
                "title": title,
                "summary": summary,
                "date": str(a.get("date") or "")[:16],
                "source": str(a.get("mediaName") or ""),
            })
    return items, "eastmoney_search"


def _fetch_announcements(code6):
    url = (
        "https://np-anotice-stock.eastmoney.com/api/security/ann?"
        f"sr=-1&page_size=6&page_index=1&ann_type=A&stock_list={code6}&f_node=0&s_node=0"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
    j = json.loads(urllib.request.urlopen(req, timeout=4.5).read().decode("utf-8"))
    lst = ((j.get("data") or {}).get("list")) or []
    out = []
    for a in lst[:6]:
        t = str(a.get("title") or "").strip()
        if t:
            cols = a.get("columns") or []
            col_name = cols[0].get("column_name", "") if cols and isinstance(cols[0], dict) else ""
            out.append({
                "title": t,
                "date": str(a.get("notice_date") or "")[:10],
                "category": col_name,
            })
    return out


def fetch_stock_intel(raw_code, name=""):
    """并行聚合个股资金流向、估值、板块联动、筹码分布、龙虎榜及新闻公告舆情。"""
    code = normalize_code(raw_code)
    cached = _cache_get(code)
    if cached:
        return cached

    c6 = code[2:]
    is_idx = bool(re.match(r"^(sh0|sz39|bj[89])", code))

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        f_tx = pool.submit(_fetch_tx_snapshot, code)
        f_em = None if is_idx else pool.submit(_fetch_em_flow_and_sector, code)
        f_kl = None if is_idx else pool.submit(_fetch_tx_kline_for_cyq, code)
        f_lhb = None if is_idx else pool.submit(_fetch_lhb, c6)
        f_news = pool.submit(_fetch_news, c6, name)
        f_ann = None if is_idx else pool.submit(_fetch_announcements, c6)

        def get_or(fut, default):
            if fut is None:
                return default
            try:
                return fut.result(timeout=6.5)
            except Exception:
                return default

        tx = get_or(f_tx, {})
        em = get_or(f_em, {})
        kl = get_or(f_kl, [])
        lhb = get_or(f_lhb, None)
        news_res = get_or(f_news, ([], "none"))
        anns = get_or(f_ann, [])

    news_list, news_src = news_res

    # 主力资金流向：优先东财精确值，若触发限流则由腾讯盘口大单净差 * 成交额估算
    main_net = em.get("main_net")
    main_net_pct = None
    flow_source = "eastmoney"
    of = tx.get("order_flow") or {}
    amt_yuan = (tx.get("amount_wan") or 0.0) * 10000.0
    if main_net is None and of and amt_yuan > 0:
        net_ratio = (of.get("big_buy_pct", 0.0) - of.get("big_sell_pct", 0.0)) / 100.0
        main_net = round(amt_yuan * net_ratio, 0)
        main_net_pct = round(net_ratio * 100.0, 2)
        flow_source = "tencent_orderflow_est"
    elif main_net is not None and amt_yuan > 0:
        main_net_pct = round(main_net / amt_yuan * 100.0, 2)

    # 筹码分布
    float_shares = None
    if tx.get("float_cap_yi") and tx.get("price") and tx["price"] > 0:
        float_shares = tx["float_cap_yi"] * 1e8 / tx["price"]
    cyq = calc_cyq_from_klines(kl, float_shares) if kl else None

    sentiment = analyze_text_sentiment(news_list, anns)

    result = {
        "code": code,
        "code6": c6,
        "name": tx.get("name") or name or c6,
        "akshare_enabled": HAS_AKSHARE,
        "valuation": {
            "pe_dynamic": tx.get("pe_dynamic"),
            "pb": tx.get("pb"),
            "roe": em.get("roe"),
            "turnover_pct": tx.get("turnover_pct"),
            "vol_ratio": tx.get("vol_ratio"),
            "float_cap_yi": tx.get("float_cap_yi"),
            "total_cap_yi": tx.get("total_cap_yi"),
        },
        "capital_flow": {
            "main_net": main_net,
            "main_net_pct": main_net_pct,
            "main_inflow": em.get("main_inflow"),
            "main_outflow": em.get("main_outflow"),
            "order_flow": of,
            "outer_vol": tx.get("outer_vol"),
            "inner_vol": tx.get("inner_vol"),
            "source": flow_source,
        },
        "sector": {
            "industry": em.get("industry") or "",
            "concept_region": em.get("concept_region") or "",
            "bench_name": tx.get("bench_name") or "",
            "bench_pct": tx.get("bench_pct"),
            "alpha_pct": tx.get("alpha_pct"),
        },
        "cyq": cyq,
        "lhb": lhb,
        "news": news_list,
        "news_source": news_src,
        "announcements": anns,
        "sentiment": sentiment,
        "updated_at": time.strftime("%H:%M:%S"),
    }
    _cache_set(code, result, ttl=45)
    return result


# ===== 4. 通用大模型代理（兼容 OpenAI / DeepSeek / 通义千问 / Kimi / 硅基流动 / Gemini / Ollama） =====
def _build_openai_endpoint(base_url):
    b = (base_url or "https://api.deepseek.com/v1").strip().rstrip("/")
    if b.endswith("/chat/completions"):
        return b
    if re.search(r"/v\d+$", b) or b.endswith("/openai"):
        return b + "/chat/completions"
    return b + "/v1/chat/completions"


def call_llm(payload):
    cfg = payload.get("config") or {}
    provider = str(cfg.get("provider") or "openai").strip().lower()
    base_url = str(cfg.get("baseUrl") or os.environ.get("LLM_BASE_URL") or "").strip()
    api_key = str(cfg.get("apiKey") or os.environ.get("LLM_API_KEY") or "").strip()
    model = str(cfg.get("model") or os.environ.get("LLM_MODEL") or "").strip()
    temperature = float(cfg.get("temperature", 0.3))
    messages = payload.get("messages") or []
    is_ping = bool(payload.get("ping"))

    if is_ping and not messages:
        messages = [{"role": "user", "content": "请仅回复“连接正常”四个字。"}]

    if not model:
        raise ValueError("未配置模型名称（如 deepseek-chat / gemini-2.5-flash / qwen3:8b）")

    is_local = any(h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0", "192.168.", "10.")) or provider == "ollama"
    is_gemini_native = (
        provider == "gemini"
        and "/openai" not in base_url
    ) or ("generativelanguage.googleapis.com" in base_url and "/openai" not in base_url)

    if not api_key and not is_local:
        raise ValueError("请先在「⚙️ AI配置」中填写 API Key（或使用本地 Ollama 模型）")

    t0 = time.time()
    if is_gemini_native:
        g_base = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        url = f"{g_base}/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(api_key)}"
        sys_parts = [m["content"] for m in messages if m.get("role") == "system" and m.get("content")]
        contents = []
        for m in messages:
            role = m.get("role")
            if role == "system":
                continue
            g_role = "model" if role == "assistant" else "user"
            contents.append({"role": g_role, "parts": [{"text": str(m.get("content") or "")}]})
        if not contents:
            contents = [{"role": "user", "parts": [{"text": "你好"}]}]
        req_body = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": 64 if is_ping else 2500,
            },
        }
        if sys_parts:
            req_body["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
        req = urllib.request.Request(
            url,
            data=json.dumps(req_body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": UA},
            method="POST",
        )
        raw = json.loads(urllib.request.urlopen(req, timeout=75).read().decode("utf-8"))
        cands = raw.get("candidates") or []
        if not cands:
            raise RuntimeError(f"Gemini 未返回候选内容: {json.dumps(raw, ensure_ascii=False)[:200]}")
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        thoughts = [p.get("text", "") for p in parts if p.get("thought")]
        texts = [p.get("text", "") for p in parts if not p.get("thought")]
        content = "\n".join(t for t in texts if t).strip()
        reasoning = "\n".join(t for t in thoughts if t).strip()
    else:
        if provider == "ollama" and not base_url:
            base_url = "http://127.0.0.1:11434/v1"
        endpoint = _build_openai_endpoint(base_url)
        req_body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if is_ping:
            req_body["max_tokens"] = 32
        headers = {"Content-Type": "application/json", "User-Agent": UA}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(req_body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        raw = json.loads(urllib.request.urlopen(req, timeout=75).read().decode("utf-8"))
        choices = raw.get("choices") or []
        if not choices:
            raise RuntimeError(f"模型返回格式异常: {json.dumps(raw, ensure_ascii=False)[:200]}")
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        reasoning = str(msg.get("reasoning_content") or "").strip()
        # 兼容部分本地模型输出 <think>...</think>
        if not reasoning and content.startswith("<think>"):
            m = re.match(r"^<think>(.*?)</think>\s*(.*)$", content, re.S)
            if m:
                reasoning, content = m.group(1).strip(), m.group(2).strip()

    return {
        "ok": True,
        "model": model,
        "content": content,
        "reasoning": reasoning,
        "elapsed_sec": round(time.time() - t0, 2),
    }


# ===== 5. HTTP 服务路由 =====
_TRADE_CALENDAR_CACHE = None


def get_trade_calendar():
    """返回近两年 A 股交易日列表（akshare 精确日历；无 akshare 时返回空）。"""
    global _TRADE_CALENDAR_CACHE
    if _TRADE_CALENDAR_CACHE is not None:
        return _TRADE_CALENDAR_CACHE
    if not HAS_AKSHARE:
        _TRADE_CALENDAR_CACHE = []
        return _TRADE_CALENDAR_CACHE
    try:
        df = ak.calendar_trade_date_hist_sina()
        dates = [str(x) for x in df["trade_date"].tolist()]
        y0 = datetime.date.today().year - 1
        y1 = datetime.date.today().year + 1
        _TRADE_CALENDAR_CACHE = [d for d in dates if d[:4].isdigit() and y0 <= int(d[:4]) <= y1]
    except Exception:
        _TRADE_CALENDAR_CACHE = []
    return _TRADE_CALENDAR_CACHE


def send_dingtalk(webhook, secret, title, text):
    """转发钉钉群机器人 markdown 消息（支持加签）。"""
    url = (webhook or "").strip()
    if not url.startswith("https://oapi.dingtalk.com/robot/send"):
        raise ValueError("非法的钉钉机器人 Webhook 地址")
    if secret:
        timestamp = str(round(time.time() * 1000))
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        url = url + ("&" if "?" in url else "?") + f"timestamp={timestamp}&sign={sign}"
    payload = json.dumps({
        "msgtype": "markdown",
        "markdown": {"title": title[:30], "text": text},
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "User-Agent": UA,
    })
    resp = urllib.request.urlopen(req, timeout=8)
    return json.loads(resp.read().decode("utf-8", "replace"))


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass

    def _send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/status":
            self._send_json(200, {
                "ok": True,
                "akshare": HAS_AKSHARE,
                "akshare_version": AK_VERSION,
                "env_llm_configured": bool(os.environ.get("LLM_API_KEY") or os.environ.get("LLM_BASE_URL")),
                "hithink_configured": bool(HITHINK_API_KEY),
            })
            return

        if path.startswith("/api/hx/"):
            subpath = "/" + path[len("/api/hx/"):]
            try:
                self._send_json(200, fetch_hithink(subpath, parsed.query))
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        if path == "/api/calendar":
            try:
                dates = get_trade_calendar()
                self._send_json(200, {"ok": True, "source": "akshare" if HAS_AKSHARE else "none", "trade_dates": dates})
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        if path.startswith("/api/gold"):
            try:
                self._send_json(200, fetch_gold())
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        if path == "/api/lhb-seats":
            code = (qs.get("code") or [""])[0]
            date = (qs.get("date") or [""])[0]
            if not code or not date:
                self._send_json(400, {"error": "missing code or date"})
                return
            try:
                seats = _fetch_lhb_seats(code, date)
                self._send_json(200, seats if seats is not None else {"date": date, "buy": [], "sell": []})
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        if path == "/api/lhb-hist":
            date = (qs.get("date") or [""])[0]
            if not date:
                self._send_json(400, {"error": "missing date"})
                return
            try:
                hist = _fetch_lhb_hist(date)
                self._send_json(200, hist)
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        if path == "/api/intel":
            code = (qs.get("code") or [""])[0]
            name = (qs.get("name") or [""])[0]
            if not code:
                self._send_json(400, {"error": "missing code"})
                return
            try:
                self._send_json(200, fetch_stock_intel(code, name))
            except Exception as e:
                self._send_json(502, {"error": str(e)})
            return

        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/ai/analyze":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw_body)
                res = call_llm(payload)
                self._send_json(200, res)
            except urllib.error.HTTPError as e:
                err_txt = ""
                try:
                    err_txt = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                self._send_json(e.code if 400 <= e.code < 600 else 502, {
                    "ok": False,
                    "error": f"大模型接口返回 HTTP {e.code}: {err_txt or e.reason}",
                })
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        if parsed.path == "/api/notify":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw_body)
                webhook = payload.get("webhook") or ""
                secret = payload.get("secret") or ""
                title = payload.get("title") or "行情提醒"
                text = payload.get("text") or ""
                if not webhook or not text:
                    self._send_json(400, {"ok": False, "error": "missing webhook or text"})
                    return
                res = send_dingtalk(webhook, secret, title, text)
                self._send_json(200, {"ok": True, "dingtalk": res})
            except Exception as e:
                self._send_json(502, {"ok": False, "error": str(e)})
            return

        self._send_json(404, {"error": "not found"})


def main():
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as httpd:
        url = f"http://127.0.0.1:{PORT}/"
        ak_msg = f"AKShare {AK_VERSION} 已启用" if HAS_AKSHARE else "标准库模式"
        print(f"自选股页面已启动: {url} [{ak_msg}]  (按 Ctrl+C 退出)")
        if not os.environ.get("NO_BROWSER"):
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n已退出")


if __name__ == "__main__":
    main()
