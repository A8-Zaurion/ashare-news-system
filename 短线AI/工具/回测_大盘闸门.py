# -*- coding: utf-8 -*-
"""大盘闸门专项回测：低开日买票，胜率/盈亏比到底会不会更差？

左总 2026-10-26 12:34 问："那大盘这个还有必要留着吗？会不会拉低我的胜率和盈亏比等等"

口径（尽量贴近模拟盘实际）：
  · 进场 = t 日**开盘价**买入（模拟盘 buy_price 就是开盘价）
  · 出场 = t+2 日**收盘价**卖出（模拟盘 hold_days=2 到期）
  · 票池代理 = 当日涨幅 2~5% 且量比 1.2~2 的票（贴近"消息推出来、已经动了一点"的特征）
    ⚠️ 不用真实候选池：候选池只有 9 个交易日，无法按大盘开盘分组。
  · 大盘 = 上证 sh000001 开盘涨跌幅 = open[t]/close[t-1]-1

输出：按大盘开盘涨跌幅分组 → 笔数 / 胜率 / 盈亏比 / 期望 / 中位

用法：python 工具/回测_大盘闸门.py
"""
import json
import os
import statistics as st
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "回测", ".ohlcv")
IDX = os.path.join(ROOT, "回测", ".sh000001.json")


def load_index():
    if os.path.exists(IDX):
        return json.load(open(IDX, encoding="utf-8"))
    import urllib.request
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
           "?symbol=sh000001&scale=240&datalen=260")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"})
    d = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore"))
    out = [{"d": x["day"], "o": float(x["open"]), "c": float(x["close"])} for x in d]
    json.dump(out, open(IDX, "w", encoding="utf-8"), ensure_ascii=False)
    return out


def main():
    idx = load_index()
    # 每个交易日的开盘涨跌幅
    gap = {}
    for i in range(1, len(idx)):
        prev_c = idx[i - 1]["c"]
        if prev_c > 0:
            gap[idx[i]["d"]] = (idx[i]["o"] / prev_c - 1) * 100
    print(f"大盘数据 {len(idx)} 天（{idx[0]['d']} ~ {idx[-1]['d']}），可算开盘涨跌幅 {len(gap)} 天\n", flush=True)

    # 收集样本：t 开盘买、t+2 收盘卖；只统计有对应大盘开盘数据的交易日
    trades = []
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
        if len(d) < 30:
            continue
        o = [x["o"] for x in d]; c = [x["c"] for x in d]; v = [x["v"] for x in d]
        for i in range(21, len(d) - 2):
            day = d[i]["d"]
            if day not in gap:
                continue
            prev = c[i - 1]
            if prev <= 0 or o[i] <= 0 or c[i + 2] <= 0:
                continue
            pct = (c[i] / prev - 1) * 100
            vm5 = sum(v[i - 4:i + 1]) / 5
            vr = v[i] / vm5 if vm5 > 0 else 0
            # 票池代理：当日涨 2~5% 且量比 1.2~2
            if not (2 <= pct < 5 and 1.2 <= vr < 2):
                continue
            # 开盘买入 → t+2 收盘卖出
            ret = (c[i + 2] / o[i] - 1) * 100
            trades.append({"day": day, "gap": gap[day], "ret": ret, "code": code})
    print(f"样本 {len(trades)} 笔（票池代理 = 当日涨2~5% 且量比1.2~2）\n", flush=True)

    def stat(sel):
        n = len(sel)
        if n < 50:
            return None
        rs = [x["ret"] for x in sel]
        win = sum(1 for r in rs if r > 0) / n * 100
        avg_win = st.mean([r for r in rs if r > 0]) if any(r > 0 for r in rs) else 0
        avg_loss = st.mean([r for r in rs if r <= 0]) if any(r <= 0 for r in rs) else 0
        pf = abs(sum(r for r in rs if r > 0) / sum(r for r in rs if r <= 0)) if any(r <= 0 for r in rs) and sum(r for r in rs if r <= 0) != 0 else 0
        return {"N": n, "胜率": win, "期望": st.mean(rs), "中位": st.median(rs),
                "平均盈": avg_win, "平均亏": avg_loss, "盈亏比": (avg_win / abs(avg_loss)) if avg_loss else 0,
                "PF": pf}

    print("【按大盘开盘涨跌幅分组】进场=开盘价，出场=t+2收盘\n", flush=True)
    print(f"{'大盘开盘':>14}{'N':>8}{'胜率':>8}{'期望':>8}{'中位':>8}{'盈亏比':>8}{'PF':>7}", flush=True)
    BINS = [(-100, -1.0), (-1.0, -0.5), (-0.5, 0), (0, 0.5), (0.5, 1.0), (1.0, 100)]
    for lo, hi in BINS:
        s = [x for x in trades if lo <= x["gap"] < hi]
        r = stat(s)
        if r:
            print(f"{f'[{lo:+.1f},{hi:+.1f})':>14}{r['N']:>8}{r['胜率']:>7.1f}%{r['期望']:>+7.2f}%"
                  f"{r['中位']:>+7.2f}%{r['盈亏比']:>7.2f}{r['PF']:>7.2f}", flush=True)
        else:
            print(f"{f'[{lo:+.1f},{hi:+.1f})':>14}{len(s):>8}  样本<50，略", flush=True)

    print("\n【闸门实际效果：现行阈值 -0.5%】", flush=True)
    blocked = [x for x in trades if x["gap"] < -0.5]
    allowed = [x for x in trades if x["gap"] >= -0.5]
    for name, s in (("被闸门挡掉的日子", blocked), ("闸门放行的日子", allowed)):
        r = stat(s)
        if r:
            print(f"  {name:<16} N={r['N']:>6}  胜率 {r['胜率']:5.1f}%  期望 {r['期望']:+.2f}%  "
                  f"盈亏比 {r['盈亏比']:.2f}", flush=True)

    print("\n【三种阈值对比】", flush=True)
    print(f"{'方案':<22}{'保留笔数':>10}{'胜率':>8}{'期望':>8}{'盈亏比':>8}", flush=True)
    for th in (None, -0.5, -1.0, -1.5):
        s = trades if th is None else [x for x in trades if x["gap"] >= th]
        r = stat(s)
        if r:
            print(f"{('不设闸门' if th is None else f'阈值 {th:+.1f}%'):<22}{r['N']:>10}"
                  f"{r['胜率']:>7.1f}%{r['期望']:>+7.2f}%{r['盈亏比']:>7.2f}", flush=True)


if __name__ == "__main__":
    main()
