# -*- coding: utf-8 -*-
"""用【真实候选池】验证技术形态：左总的票池里，哪些特征真的对应次日大涨。

数据：
  · 候选池 = 回测/.rows_full.json（1249 条历史候选，含 date + code）
  · 行情   = 回测/.ohlcv（2558 只日线 OHLCV）

口径（自己算，不用 rows_full 的 day1/day3 —— 实测那两个字段与"当日涨幅"对得上、
      与"次日涨幅"对不上，不能直接用来验证次日表现）：
  · 特征：用选股日 t 及之前的 K 线
  · next_pct   = c[t+1]/c[t]-1
  · next_trade = c[t+1]/o[t+1]-1

⚠️ 样本限制：候选池只有 9 个交易日（2026-09-03~09-18）、能匹配行情的更少，
   分组后每组可能只有几十条 —— **只作方向参考，不当显著性证据**。
"""
import json
import os
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "回测", ".ohlcv")
POOL = os.path.join(ROOT, "回测", ".rows_full.json")
LIMIT_UP = 9.5


def _mean(a):
    return sum(a) / len(a) if a else 0.0


def build():
    pool = json.load(open(POOL, encoding="utf-8"))
    cache = {}
    rows, miss = [], 0
    for r in pool:
        code, date = r["code"], r["date"]
        if code not in cache:
            p = os.path.join(DATA, f"{code}.json")
            cache[code] = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
        d = cache[code]
        if not d:
            miss += 1
            continue
        idx = {x["d"]: i for i, x in enumerate(d)}
        i = idx.get(date)
        if i is None or i < 60 or i + 1 >= len(d):
            miss += 1
            continue
        o = [x["o"] for x in d]; h = [x["h"] for x in d]
        l = [x["l"] for x in d]; c = [x["c"] for x in d]; v = [x["v"] for x in d]
        cp = c[i - 1]
        if cp <= 0 or o[i + 1] <= 0:
            continue
        hi60 = max(h[i - 59:i + 1])
        vm5 = _mean(v[i - 4:i + 1]); vm20 = _mean(v[i - 19:i + 1])
        ma5 = _mean(c[i - 4:i + 1]); ma10 = _mean(c[i - 9:i + 1]); ma20 = _mean(c[i - 19:i + 1])
        rng = h[i] - l[i]
        rows.append({
            "code": code, "date": date,
            "next_pct": (c[i + 1] / c[i] - 1) * 100,
            "next_trade": (c[i + 1] / o[i + 1] - 1) * 100,
            "dd60": (hi60 - c[i]) / hi60 * 100,
            "pct": (c[i] / cp - 1) * 100,
            "gap": (o[i] / cp - 1) * 100,
            "vr5": (v[i] / vm5) if vm5 > 0 else 1.0,
            "vol_trend": (vm5 / vm20) if vm20 > 0 else 1.0,
            "cpos": ((c[i] - l[i]) / rng) if rng > 0 else 0.5,
            "ma_align": "多头" if ma5 > ma10 > ma20 else ("空头" if ma5 < ma10 < ma20 else "纠缠"),
            "new_high20": 1 if c[i] >= max(c[i - 19:i]) else 0,
            "dev20": (c[i] / ma20 - 1) * 100 if ma20 else 0.0,
        })
    return rows, len(pool), miss


def rep(name, sel, base5):
    n = len(sel)
    if n < 30:
        return f"{name:<30} N={n:>4} 样本太少"
    up95 = sum(1 for r in sel if r["next_pct"] >= LIMIT_UP) / n * 100
    up5 = sum(1 for r in sel if r["next_pct"] >= 5) / n * 100
    return (f"{name:<30} N={n:>4}  ≥5%={up5:5.1f}%(x{up5/base5:.1f})  "
            f"≥9.5%={up95:5.1f}%  次日={_mean([r['next_pct'] for r in sel]):+5.2f}%  "
            f"开盘买={_mean([r['next_trade'] for r in sel]):+5.2f}%")


def main():
    rows, total, miss = build()
    n = len(rows)
    base5 = sum(1 for r in rows if r["next_pct"] >= 5) / n * 100
    base95 = sum(1 for r in rows if r["next_pct"] >= LIMIT_UP) / n * 100
    print(f"候选池 {total} 条 → 能匹配行情并算出的 {n} 条（缺 {miss}）", flush=True)
    print(f"【候选池基准】≥5% {base5:.2f}% ｜ ≥9.5% {base95:.2f}% ｜ "
          f"次日 {_mean([r['next_pct'] for r in rows]):+.2f}% ｜ "
          f"开盘买 {_mean([r['next_trade'] for r in rows]):+.2f}%\n", flush=True)

    TESTS = [
        ("全部候选", lambda r: True),
        ("─ 高开>2%", lambda r: r["gap"] > 2),
        ("─ 高开>2% + 多头", lambda r: r["gap"] > 2 and r["ma_align"] == "多头"),
        ("─ 高开>2% + 放量1.5+", lambda r: r["gap"] > 2 and r["vr5"] > 1.5),
        ("─ 均线多头", lambda r: r["ma_align"] == "多头"),
        ("─ 均线空头", lambda r: r["ma_align"] == "空头"),
        ("─ 创20日新高", lambda r: r["new_high20"] == 1),
        ("─ 放量 1.8-3", lambda r: 1.8 <= r["vr5"] < 3),
        ("─ 缩量 <0.8", lambda r: r["vr5"] < 0.8),
        ("─ 深跌45%+", lambda r: r["dd60"] >= 45),
        ("─ 中间位置 10-30%", lambda r: 10 <= r["dd60"] < 30),
        ("─ 当日涨5-9.5%", lambda r: 5 <= r["pct"] < 9.5),
        ("─ 当日跌超5%", lambda r: r["pct"] <= -5),
        ("─ 偏离MA20 >+10%", lambda r: r["dev20"] > 10),
        ("─ 偏离MA20 -5~0", lambda r: -5 <= r["dev20"] < 0),
    ]
    for name, fn in TESTS:
        print(rep(name, [r for r in rows if fn(r)], base5), flush=True)

    # 全市场同条件对照（传进来比较，避免误以为候选池更好）
    print("\n注：括号内 x 倍数 = 相对候选池基准（≥5% 的倍数）", flush=True)


if __name__ == "__main__":
    main()
