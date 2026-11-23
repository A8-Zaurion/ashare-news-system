# -*- coding: utf-8 -*-
"""板块 N 日累计涨幅（给初筛「七问 · Q4 板块是否透支」提供真实行情，不靠 AI 猜）

左总 2026-10-17："这个K线还有那些数据，我记得是接了API的，你自己想办法拉一下"

【数据源】新浪日K（实测 2026-10-17 可用，返回上一交易日收盘）
    https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData
  ⚠️ 本地 stockdb（:7899）实测连不上（Connect timeout）→ 失败自动跳过，只用新浪。
  ⚠️ 腾讯 2026-08-29 起被 WAF 501，不用。东财 push2his 不可用。

【算法】板块成分股（src/配置/sector_constituents.json）等间隔抽样 N 只 →
        每只取最近 k+1 根收盘 → 个股 k 日涨幅 → 板块 = 等权平均。
  抽样精度实测（2026-10-17，3 日口径）：
    半导体 全量497只 -6.45% vs 抽样20只 -7.37%（差 0.92pp）
    光伏   全量379只 -5.88% vs 抽样20只 -4.85%（差 1.03pp）
    有色金属 全量141只 -5.41% vs 抽样15只 -5.92%（差 0.51pp）
    煤炭   全量 67只 -2.83% vs 抽样15只 -2.72%（差 0.11pp）
  ⇒ 15~20 只抽样误差约 ±1pp，对"是否≥15%"这种粗判足够。
  ⇒ 全量拉 11123 只成分股要约 6 分钟，抽样只对"消息涉及的那几个板块"算 ≈ 秒级。

【用法】
    python 工具/板块三日涨幅.py --sec 半导体 光伏 有色金属
    python 工具/板块三日涨幅.py --sec 全部 --n 12          # 204 个板块全扫（约 2 分钟）
    python 工具/板块三日涨幅.py --from-filtered            # 直接算今日入选消息的 ai_sectors
输出：{板块: {"ret": 累计涨幅%, "n": 参与只数, "asof": 最后一根K线日期}}
"""
import argparse
import json
import os
import sys
import time
import urllib.request
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CB = _ROOT / "src" / "配置" / "sector_constituents.json"
_FILTERED = _ROOT / "src" / "配置" / ".filtered_news.json"
_CACHE = _ROOT / "日志" / ".sector_ret_cache.json"
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://finance.sina.com.cn/"}


def _sym(code: str) -> str:
    return ("sh" if code.startswith(("6", "9")) else "sz") + code


def _daily(code: str, n: int, retries: int = 3) -> list:
    """取最近 n 根日线收盘 [(day, close)]。失败退避重试（新浪并发高了会限流）。"""
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
           f"?symbol={_sym(code)}&scale=240&datalen={n}")
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=_UA)
            d = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "ignore"))
            out = [(str(x["day"])[:10], float(x["close"]))
                   for x in d if x.get("day") and x.get("close")]
            if out:
                return out
        except Exception:
            pass
        time.sleep(0.25 * (i + 1))       # 退避：0.25 / 0.5 / 0.75 秒
    return []


def _sample(lst: list, n: int) -> list:
    """等间隔抽样（避免取到清一色沪市/大盘股）。"""
    if len(lst) <= n:
        return list(lst)
    step = len(lst) / n
    return [lst[int(i * step)] for i in range(n)]


def sector_ret(sec: str, cb: dict, k: int = 3, n: int = 15, workers: int = 4) -> dict:
    codes = cb.get(sec) or []
    if not codes:
        return {"ret": None, "n": 0, "asof": "", "err": "板块不在成分股字典里"}
    picked = _sample(codes, n)
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda c: _daily(c, k + 2), picked))
    rs, asof = [], ""
    for kl in res:
        if len(kl) < k + 1:
            continue
        c = [x[1] for x in kl[-(k + 1):]]
        if c[0] <= 0:
            continue
        rs.append((c[-1] / c[0] - 1) * 100)
        asof = max(asof, kl[-1][0])
    if not rs:
        return {"ret": None, "n": 0, "asof": asof, "err": "无有效K线"}
    return {"ret": round(statistics.mean(rs), 2), "n": len(rs), "asof": asof}


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", nargs="*", default=None, help="板块名列表；写 全部 则扫全字典")
    ap.add_argument("--from-filtered", action="store_true", help="算今日入选消息的 ai_sectors")
    ap.add_argument("--k", type=int, default=3, help="累计几个交易日（默认 3）")
    ap.add_argument("--n", type=int, default=15, help="每板块抽样只数（默认 15）")
    ap.add_argument("--workers", type=int, default=4, help="并发数（默认 4，太高会被新浪限流）")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()

    cb = json.loads(_CB.read_text(encoding="utf-8"))
    if a.sec == ["全部"]:
        secs = list(cb)
    elif a.from_filtered:
        fy = json.loads(_FILTERED.read_text(encoding="utf-8"))
        secs = sorted({s for v in (fy.get("ai_sectors") or {}).values() for s in (v or [])})
    else:
        secs = a.sec or []
    if not secs:
        ap.error("要么 --sec 板块名，要么 --from-filtered")

    cache = {}
    if _CACHE.exists() and not a.no_cache:
        try:
            c = json.loads(_CACHE.read_text(encoding="utf-8"))
            if c.get("date") == _today() and c.get("k") == a.k:
                cache = c.get("data") or {}
        except Exception:
            cache = {}

    out, miss = {}, []
    for s in secs:
        if s in cache:
            out[s] = cache[s]
            continue
        r = sector_ret(s, cb, k=a.k, n=a.n, workers=a.workers)
        out[s] = r
        if r["ret"] is None:
            miss.append(s)

    try:
        _CACHE.write_text(json.dumps({"date": _today(), "k": a.k, "data": out},
                                     ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    ok = {s: v for s, v in out.items() if v["ret"] is not None}
    print(f"板块 {len(secs)} 个 → 算得出 {len(ok)} 个 ｜ {a.k} 日累计涨幅（数据截至 {ok and max(v['asof'] for v in ok.values())}）")
    for s, v in sorted(ok.items(), key=lambda x: -x[1]["ret"]):
        flag = " 🔴已透支(≥15%)" if v["ret"] >= 15 else ""
        print(f"  {s:12s} {v['ret']:+7.2f}%  ({v['n']}只){flag}")
    if miss:
        print(f"\n⚠️ 算不出 {len(miss)} 个（板块名不在 sector_constituents.json 里 / 无K线）：")
        print("   " + "、".join(miss))
    print(f"\nJSON: {json.dumps(ok, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
