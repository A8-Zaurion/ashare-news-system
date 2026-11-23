# -*- coding: utf-8 -*-
"""技术形态【组合】回测：单因子好看不代表能叠加，这里验证多条件同时满足时的表现。

承接 `回测_技术形态次日表现.py` 的单因子结论，测 10 个可落地（能写成选股条件）的组合。

口径同前（无前视偏差）：
  · 特征只用 t 及之前
  · next_pct   = c[t+1]/c[t]-1    次日涨跌幅
  · next_trade = c[t+1]/o[t+1]-1  次日开盘买、收盘卖（贴合 9:31 买入）

用法：python 工具/回测_技术形态组合.py
"""
import json
import os
import statistics as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "回测", ".ohlcv")
LIMIT_UP = 9.5


def _mean(a):
    return sum(a) / len(a) if a else 0.0


def build_rows():
    rows = []
    for fn in os.listdir(DATA):
        if not fn.endswith(".json"):
            continue
        code = fn[:-5]
        if code.startswith(("8", "4")):
            continue
        try:
            d = json.load(open(os.path.join(DATA, fn), encoding="utf-8"))
        except Exception:
            continue
        if len(d) < 90:
            continue
        o = [x["o"] for x in d]; h = [x["h"] for x in d]
        l = [x["l"] for x in d]; c = [x["c"] for x in d]
        v = [x["v"] for x in d]

        ma5 = [None] * len(c); ma10 = [None] * len(c); ma20 = [None] * len(c)
        s5 = s10 = s20 = 0.0
        for i in range(len(c)):
            s5 += c[i]; s10 += c[i]; s20 += c[i]
            if i >= 5:  s5 -= c[i - 5]
            if i >= 10: s10 -= c[i - 10]
            if i >= 20: s20 -= c[i - 20]
            if i >= 4:  ma5[i] = s5 / 5
            if i >= 9:  ma10[i] = s10 / 10
            if i >= 19: ma20[i] = s20 / 20

        for i in range(60, len(c) - 1):
            cp = c[i - 1]
            if cp <= 0 or o[i + 1] <= 0:
                continue
            hi60 = max(h[max(0, i - 59):i + 1])
            if hi60 <= 0:
                continue
            vm5 = _mean(v[i - 4:i + 1]); vm20 = _mean(v[i - 19:i + 1])
            rng = h[i] - l[i]
            rows.append({
                "next_pct": (c[i + 1] / c[i] - 1) * 100,
                "next_trade": (c[i + 1] / o[i + 1] - 1) * 100,
                "dd60": (hi60 - c[i]) / hi60 * 100,
                "pct": (c[i] / cp - 1) * 100,
                "gap": (o[i] / cp - 1) * 100,
                "amp": (h[i] - l[i]) / cp * 100,
                "vr5": (v[i] / vm5) if vm5 > 0 else 1.0,
                "vol_trend": (vm5 / vm20) if vm20 > 0 else 1.0,
                "cpos": ((c[i] - l[i]) / rng) if rng > 0 else 0.5,
                "new_high20": 1 if c[i] >= max(c[max(0, i - 19):i]) else 0,
                "ma_align": ("多头" if (ma5[i] and ma20[i] and ma5[i] > ma10[i] > ma20[i])
                             else ("空头" if (ma5[i] and ma20[i] and ma5[i] < ma10[i] < ma20[i])
                                   else "纠缠")),
                "ma20_slope": ((ma20[i] / ma20[i - 5] - 1) * 100) if (ma20[i] and ma20[i - 5]) else 0.0,
                "dev20": ((c[i] / ma20[i] - 1) * 100) if ma20[i] else 0.0,
            })
    return rows


def rep(name, sel, base5, base95, rows_n):
    n = len(sel)
    if n < 200:
        return f"{name:<34} 样本仅 {n}（<200，不下结论）"
    up95 = sum(1 for r in sel if r["next_pct"] >= LIMIT_UP) / n * 100
    up5 = sum(1 for r in sel if r["next_pct"] >= 5) / n * 100
    avg = _mean([r["next_pct"] for r in sel])
    tr = _mean([r["next_trade"] for r in sel])
    lift = up5 / base5 if base5 else 0
    return (f"{name:<34} N={n:>7}  ≥9.5%={up95:5.2f}%  ≥5%={up5:5.2f}%(x{lift:.1f})  "
            f"次日={avg:+5.2f}%  开盘买={tr:+5.2f}%")


def main():
    print("加载...", flush=True)
    rows = build_rows()
    n = len(rows)
    base5 = sum(1 for r in rows if r["next_pct"] >= 5) / n * 100
    base95 = sum(1 for r in rows if r["next_pct"] >= LIMIT_UP) / n * 100
    print(f"样本 {n} ｜ 基准：≥9.5% {base95:.2f}% ｜ ≥5% {base5:.2f}% ｜ "
          f"开盘买 {_mean([r['next_trade'] for r in rows]):+.2f}%\n", flush=True)

    COMBOS = [
        # ── A 强势突破 ──
        ("A1 创20日新高+量能放大", lambda r: r["new_high20"] == 1 and r["vol_trend"] > 1.5),
        ("A2 新高+多头+MA20上行", lambda r: r["new_high20"] == 1 and r["ma_align"] == "多头" and r["ma20_slope"] > 3),
        ("A3 新高+放量+收盘在高位", lambda r: r["new_high20"] == 1 and r["vr5"] > 1.8 and r["cpos"] > 0.7),
        # ── B 深跌反抽 ──
        ("B1 深跌45%+", lambda r: r["dd60"] >= 45),
        ("B2 深跌45%+放量", lambda r: r["dd60"] >= 45 and r["vr5"] > 1.5),
        ("B3 深跌45%+当日跌5%+", lambda r: r["dd60"] >= 45 and r["pct"] <= -5),
        ("B4 深跌60%+", lambda r: r["dd60"] >= 60),
        # ── C 准涨停 ──
        ("C1 当日涨5-9.5%", lambda r: 5 <= r["pct"] < 9.5),
        ("C2 涨5-9.5%+放量1.8-3", lambda r: 5 <= r["pct"] < 9.5 and 1.8 <= r["vr5"] < 3),
        ("C3 涨5-9.5%+收盘在高位", lambda r: 5 <= r["pct"] < 9.5 and r["cpos"] > 0.7),
        # ── D 高开强势 ──
        ("D1 高开>2%+放量", lambda r: r["gap"] > 2 and r["vr5"] > 1.5),
        ("D2 高开>2%+多头", lambda r: r["gap"] > 2 and r["ma_align"] == "多头"),
        # ── E 均线强势但未过热 ──
        ("E1 多头+MA20上行+偏离5-10%", lambda r: r["ma_align"] == "多头" and r["ma20_slope"] > 3
                                                and 5 <= r["dev20"] < 10),
        ("E2 多头+连涨但振幅<6%", lambda r: r["ma_align"] == "多头" and r["amp"] < 6 and r["dev20"] > 5),
        # ── F 组合排除「中间位置」后的强势 ──
        ("F1 新高+放量+非中间位置", lambda r: r["new_high20"] == 1 and r["vol_trend"] > 1.5
                                            and not (10 <= r["dd60"] < 30)),
    ]

    res = []
    for name, fn in COMBOS:
        sel = [r for r in rows if fn(r)]
        line = rep(name, sel, base5, base95, n)
        print(line, flush=True)
        if len(sel) >= 200:
            res.append({
                "组": name, "N": len(sel),
                "≥9.5%": sum(1 for r in sel if r["next_pct"] >= LIMIT_UP) / len(sel) * 100,
                "≥5%": sum(1 for r in sel if r["next_pct"] >= 5) / len(sel) * 100,
                "次日": _mean([r["next_pct"] for r in sel]),
                "开盘买": _mean([r["next_trade"] for r in sel]),
            })

    res.sort(key=lambda x: -x["开盘买"])
    print("\n【按「开盘买入收益」排序】（这个才是真能赚到的）", flush=True)
    print(f"{'组':<34}{'N':>8}{'≥5%':>8}{'≥9.5%':>8}{'开盘买':>9}{'次日':>8}", flush=True)
    for x in res:
        print(f"{x['组']:<34}{x['N']:>8}{x['≥5%']:>7.2f}%{x['≥9.5%']:>7.2f}%"
              f"{x['开盘买']:>8.2f}%{x['次日']:>7.2f}%", flush=True)

    with open(os.path.join(ROOT, "回测", ".tech_combo.json"), "w", encoding="utf-8") as f:
        json.dump({"n": n, "base5": base5, "base95": base95, "res": res}, f,
                  ensure_ascii=False, indent=1)
    print("\n明细已存 回测/.tech_combo.json", flush=True)


if __name__ == "__main__":
    main()
