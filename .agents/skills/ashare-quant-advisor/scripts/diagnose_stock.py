# -*- coding: utf-8 -*-
"""CLI diagnostic helper for the ashare-quant-advisor skill.

Fetches real-time quotes, forward-adjusted daily/weekly K-lines, multi-factor
technical indicators (MA, MACD, RSI, KDJ, BOLL, ATR14, BIAS), plus capital flow,
chip distribution, sector linkage, Dragon-Tiger list, and news/announcements
via start.fetch_stock_intel().
"""
import argparse
import json
import math
import os
import sys
import urllib.request

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def normalize_code(raw):
    s = str(raw).strip().lower()
    if s.startswith(("sh", "sz", "bj")) and len(s) == 8:
        return s
    c6 = "".join(ch for ch in s if ch.isdigit())[-6:]
    if c6.startswith(("5", "6")):
        return "sh" + c6
    if c6.startswith(("0", "1", "3")):
        return "sz" + c6
    if c6.startswith(("4", "8", "9")):
        return "bj" + c6
    return "sh" + c6


def fetch_kline(code, period="day", count=160):
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},{period},,,{count},qfq"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
    k = (raw.get("data") or {}).get(code) or {}
    rows = k.get(f"qfq{period}") or k.get(period) or []
    out = []
    for r in rows:
        if len(r) >= 6:
            out.append({
                "date": r[0], "o": float(r[1]), "c": float(r[2]),
                "h": float(r[3]), "l": float(r[4]), "v": float(r[5]),
            })
    return out, (k.get("qt") or {}).get(code) or []


def ema_series(vals, span):
    if not vals:
        return []
    k = 2.0 / (span + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def compute_indicators(rows):
    if len(rows) < 30:
        return {"error": "insufficient_kline_bars", "bars": len(rows)}
    closes = [r["c"] for r in rows]
    n = len(rows)

    def ma(w):
        return round(sum(closes[-w:]) / w, 3) if n >= w else None

    ma5, ma10, ma20 = ma(5), ma(10), ma(20)
    ma60 = ma(60)
    c = closes[-1]

    # MACD(12,26,9)
    e12, e26 = ema_series(closes, 12), ema_series(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema_series(dif, 9)
    macd = [2 * (a - b) for a, b in zip(dif, dea)]

    # RSI(14)
    g = l = 0.0
    for i in range(n - 14, n):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            g += d
        else:
            l -= d
    rsi14 = 100.0 if l == 0 else round(100 - 100 / (1 + (g / 14) / (l / 14)), 2)

    # KDJ(9,3,3)
    k_val = d_val = 50.0
    for i in range(max(0, n - 30), n):
        win = rows[max(0, i - 8): i + 1]
        hh = max(x["h"] for x in win)
        ll = min(x["l"] for x in win)
        rsv = 50.0 if hh == ll else (rows[i]["c"] - ll) / (hh - ll) * 100
        k_val = (2 / 3) * k_val + (1 / 3) * rsv
        d_val = (2 / 3) * d_val + (1 / 3) * k_val
    j_val = 3 * k_val - 2 * d_val

    # BOLL(20, 2)
    mean20 = sum(closes[-20:]) / 20
    std20 = math.sqrt(sum((x - mean20) ** 2 for x in closes[-20:]) / 20)
    boll_up = round(mean20 + 2 * std20, 2)
    boll_low = round(mean20 - 2 * std20, 2)

    # ATR(14)
    trs = []
    for i in range(n - 14, n):
        pc = rows[i - 1]["c"]
        tr = max(rows[i]["h"] - rows[i]["l"], abs(rows[i]["h"] - pc), abs(rows[i]["l"] - pc))
        trs.append(tr)
    atr14 = round(sum(trs) / len(trs), 3)

    h20 = max(r["h"] for r in rows[-20:])
    l20 = min(r["l"] for r in rows[-20:])
    bias5 = round((c - ma5) / ma5 * 100, 2) if ma5 else 0.0
    bias20 = round((c - ma20) / ma20 * 100, 2) if ma20 else 0.0

    sniper = round(max(l20, min(ma10 or c, ma20 or c)), 2)
    stop_loss = round(max(l20 * 0.97, min(ma20 or c, c - 2.0 * atr14)), 2)
    target = round(max(h20, c + 2.5 * atr14), 2)
    rr = round((target - c) / max(0.01, c - stop_loss), 2)

    return {
        "close": c,
        "ma": {"ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60},
        "bias": {"bias5_pct": bias5, "bias20_pct": bias20},
        "macd": {"dif": round(dif[-1], 3), "dea": round(dea[-1], 3), "hist": round(macd[-1], 3)},
        "rsi14": rsi14,
        "kdj": {"k": round(k_val, 1), "d": round(d_val, 1), "j": round(j_val, 1)},
        "boll": {"upper": boll_up, "mid": round(mean20, 2), "lower": boll_low},
        "atr14": atr14,
        "range20": {"high20": h20, "low20": l20},
        "levels": {"sniper": sniper, "stop_loss": stop_loss, "target": target, "risk_reward": rr},
    }


def main():
    parser = argparse.ArgumentParser(description="Diagnose A-share stocks or held positions.")
    parser.add_argument("--codes", default="", help="Comma-separated codes, e.g. sh600519,sz000001")
    parser.add_argument("--positions", default="", help="JSON array of {code, cost, shares}")
    args = parser.parse_args()

    try:
        import start as backend
    except Exception:
        backend = None

    targets = []
    if args.positions:
        for p in json.loads(args.positions):
            targets.append({
                "code": normalize_code(p["code"]),
                "cost": float(p.get("cost", 0)),
                "shares": float(p.get("shares", 0)),
            })
    if args.codes:
        for c in args.codes.split(","):
            c = c.strip()
            if c:
                nc = normalize_code(c)
                if not any(t["code"] == nc for t in targets):
                    targets.append({"code": nc})

    if not targets:
        parser.error("Provide --codes or --positions")

    results = []
    for t in targets:
        code = t["code"]
        item = {"code": code}
        try:
            day_rows, qt = fetch_kline(code, "day", 160)
            week_rows, _ = fetch_kline(code, "week", 60)
            name = qt[1] if len(qt) > 1 else code
            price = float(qt[3]) if len(qt) > 3 and qt[3] else (day_rows[-1]["c"] if day_rows else 0)
            item["name"] = name
            item["price"] = price
            item["daily_tech"] = compute_indicators(day_rows)
            if len(week_rows) >= 20:
                wc = [r["c"] for r in week_rows]
                item["weekly_trend"] = {
                    "close": wc[-1],
                    "w_ma10": round(sum(wc[-10:]) / 10, 2),
                    "w_ma20": round(sum(wc[-20:]) / 20, 2),
                    "bullish": wc[-1] >= sum(wc[-20:]) / 20,
                }
        except Exception as e:
            item["kline_error"] = str(e)

        if "cost" in t and t["cost"] > 0 and item.get("price"):
            pnl = (item["price"] - t["cost"]) * t.get("shares", 0)
            pnl_pct = (item["price"] - t["cost"]) / t["cost"] * 100
            item["position"] = {
                "cost": t["cost"],
                "shares": t.get("shares", 0),
                "market_value": round(item["price"] * t.get("shares", 0), 2),
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
            }

        if backend and hasattr(backend, "fetch_stock_intel"):
            try:
                item["intel"] = backend.fetch_stock_intel(code, item.get("name", ""))
            except Exception as e:
                item["intel_error"] = str(e)

        results.append(item)

    print(json.dumps({"stocks": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
