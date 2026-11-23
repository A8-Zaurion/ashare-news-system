# -*- coding: utf-8 -*-
"""技术形态 → 次日大涨概率 回测（2026-10-24 左总要求）

问题：从"消息→板块→个股"推出的一批票里，**什么 K 线形态的票，第二天更容易大涨/逼近涨停？**

方法（无前视偏差）：
  对每只票的每个交易日 t：
    · 特征只用 t 及之前的数据算（绝不用 t+1）
    · 结果看 t+1：
        next_pct   = c[t+1]/c[t]-1      ← 次日涨跌幅（判断"大涨/涨停"）
        next_trade = c[t+1]/o[t+1]-1    ← 次日开盘买入、收盘卖出（贴合"9:31 买入"的真实可交易收益）
  ST 无法从代码识别、涨跌停买不进等现实约束本脚本**未处理**（结论里会标注）。

输出：每个特征分组 → 样本数 / 次日≥9.5%概率 / ≥5%概率 / 次日均值 / 开盘买入均值

用法：python 工具/回测_技术形态次日表现.py
"""
import json
import os
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "回测", ".ohlcv")

MA_LIMIT_UP = 9.5      # 主板涨停近似（创业板20%，本脚本不区分板块）


def _mean(a):
    return sum(a) / len(a) if a else 0.0


def _ma_at(closes, i, n):
    if i + 1 < n:
        return None
    return sum(closes[i - n + 1:i + 1]) / n


def build_rows():
    """返回 [{feat...}, ...] 每个样本一行。"""
    rows = []
    files = [f for f in os.listdir(DATA) if f.endswith(".json")]
    for fn in files:
        code = fn[:-5]
        if code.startswith(("8", "4")):      # 排除北交所
            continue
        try:
            d = json.load(open(os.path.join(DATA, fn), encoding="utf-8"))
        except Exception:
            continue
        if len(d) < 90:
            continue
        dates = [x["d"] for x in d]
        o = [x["o"] for x in d]; h = [x["h"] for x in d]
        l = [x["l"] for x in d]; c = [x["c"] for x in d]
        v = [x["v"] for x in d]

        # 预计算滚动均线（避免 O(n^2)）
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
            rng = h[i] - l[i]

            feat = {
                "code": code, "date": dates[i],
                "next_pct": (c[i + 1] / c[i] - 1) * 100,
                "next_trade": (c[i + 1] / o[i + 1] - 1) * 100,
                "dd60": (hi60 - c[i]) / hi60 * 100,
                "pct": (c[i] / cp - 1) * 100,
                "gap": (o[i] / cp - 1) * 100,
                "amp": (h[i] - l[i]) / cp * 100 if cp else 0,
                "body": ((c[i] - o[i]) / rng) if rng > 0 else 0,
                "cpos": ((c[i] - l[i]) / rng) if rng > 0 else 0.5,
                "vr5": (v[i] / _mean(v[i - 4:i + 1])) if i >= 5 and _mean(v[i - 4:i + 1]) > 0 else 1.0,
                "vr20": (v[i] / _mean(v[i - 19:i + 1])) if i >= 20 and _mean(v[i - 19:i + 1]) > 0 else 1.0,
                "vol_trend": (_mean(v[i - 4:i + 1]) / _mean(v[i - 19:i + 1])) if i >= 20 and _mean(v[i - 19:i + 1]) > 0 else 1.0,
                "new_high20": 1 if c[i] >= max(c[max(0, i - 19):i]) else 0,
                "up_days": 0,
            }
            k = 0
            while i - k - 1 >= 0 and c[i - k] > c[i - k - 1]:
                k += 1
                if k >= 6:
                    break
            feat["up_days"] = k

            if ma5[i] and ma10[i] and ma20[i]:
                if ma5[i] > ma10[i] > ma20[i]:
                    feat["ma_align"] = "多头(5>10>20)"
                elif ma5[i] < ma10[i] < ma20[i]:
                    feat["ma_align"] = "空头(5<10<20)"
                else:
                    feat["ma_align"] = "纠缠"
                feat["dev20"] = (c[i] / ma20[i] - 1) * 100
            else:
                feat["ma_align"] = "数据不足"
                feat["dev20"] = 0.0

            if ma20[i] and ma20[i - 5]:
                feat["ma20_slope"] = (ma20[i] / ma20[i - 5] - 1) * 100
            else:
                feat["ma20_slope"] = 0.0

            rows.append(feat)
    return rows


# ── 分组定义（区间左闭右开；字符串型直接相等）──
BUCKETS = {
    "dd60 距60日高回撤%": [(-1, 5), (5, 10), (10, 20), (20, 30), (30, 45), (45, 60), (60, 1000)],
    "pct 当日涨幅%":       [(-100, -5), (-5, -2), (-2, 0), (0, 2), (2, 5), (5, 9.5), (9.5, 100)],
    "ma_align 均线排列":   "cat",
    "dev20 距MA20偏离%":   [(-100, -10), (-10, -5), (-5, 0), (0, 5), (5, 10), (10, 100)],
    "vr5 量/5日均量":      [(0, 0.6), (0.6, 0.8), (0.8, 1.2), (1.2, 1.8), (1.8, 3), (3, 100)],
    "amp 当日振幅%":       [(0, 2), (2, 4), (4, 6), (6, 9), (9, 100)],
    "body 实体(阳为正)":   [(-2, -0.5), (-0.5, 0), (0, 0.5), (0.5, 2)],
    "cpos 收盘位置":       [(0, 0.3), (0.3, 0.7), (0.7, 1.01)],
    "gap 开盘缺口%":       [(-100, -2), (-2, 0), (0, 2), (2, 100)],
    "up_days 连涨天数":    [(0, 1), (1, 2), (2, 3), (3, 4), (4, 10)],
    "vol_trend 近5/近20量": [(0, 0.7), (0.7, 1.0), (1.0, 1.5), (1.5, 100)],
    "ma20_slope MA20斜率%": [(-100, -3), (-3, 0), (0, 3), (3, 100)],
    "new_high20 创20日新高": "cat",
}


def stat(groups, key):
    out = []
    for k, arr in groups.items():
        if len(arr) < 300:      # 样本太少不给结论
            continue
        n = len(arr)
        up95 = sum(1 for r in arr if r["next_pct"] >= MA_LIMIT_UP) / n * 100
        up5 = sum(1 for r in arr if r["next_pct"] >= 5) / n * 100
        out.append({
            "组": k, "N": n,
            "次日≥9.5%": up95, "次日≥5%": up5,
            "次日均值": _mean([r["next_pct"] for r in arr]),
            "开盘买均值": _mean([r["next_trade"] for r in arr]),
        })
    out.sort(key=lambda x: -x["次日≥5%"])
    return out


def main():
    print("加载数据...", flush=True)
    rows = build_rows()
    print(f"样本总数 {len(rows)}，涉及 {len({r['code'] for r in rows})} 只票\n", flush=True)

    base95 = sum(1 for r in rows if r["next_pct"] >= MA_LIMIT_UP) / len(rows) * 100
    base5 = sum(1 for r in rows if r["next_pct"] >= 5) / len(rows) * 100
    print(f"【基准】全样本：次日≥9.5% {base95:.2f}% ｜ 次日≥5% {base5:.2f}% ｜ "
          f"次日均值 {_mean([r['next_pct'] for r in rows]):.2f}% ｜ "
          f"开盘买均值 {_mean([r['next_trade'] for r in rows]):.2f}%\n", flush=True)

    all_stat = {}
    for name, spec in BUCKETS.items():
        groups = defaultdict(list)
        if spec == "cat":
            for r in rows:
                groups[str(r[name.split()[0]])].append(r)
        else:
            for r in rows:
                val = r[name.split()[0]]
                for lo, hi in spec:
                    if lo <= val < hi:
                        label = f"[{lo:g},{hi:g})"
                        groups[label].append(r)
                        break
        res = stat(groups, name)
        all_stat[name] = res
        print(f"━━ {name} ━━  （基准 ≥5%: {base5:.2f}%）", flush=True)
        print(f"{'组':>16} {'N':>7} {'≥9.5%':>7} {'≥5%':>7} {'次日均值':>9} {'开盘买':>8}", flush=True)
        for x in res:
            flag = " 🔥" if x["次日≥5%"] >= base5 * 1.5 else ""
            print(f"{x['组']:>16} {x['N']:>7} {x['次日≥9.5%']:>6.2f}% {x['次日≥5%']:>6.2f}% "
                  f"{x['次日均值']:>8.2f}% {x['开盘买均值']:>7.2f}%{flag}", flush=True)
        print("", flush=True)

    with open(os.path.join(ROOT, "回测", ".tech_stat.json"), "w", encoding="utf-8") as f:
        json.dump({"base": {"n": len(rows), "up95": base95, "up5": base5},
                   "rows": len(rows), "stat": all_stat}, f, ensure_ascii=False, indent=1)
    print("明细已存 回测/.tech_stat.json", flush=True)


if __name__ == "__main__":
    main()
