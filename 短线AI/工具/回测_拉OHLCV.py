# -*- coding: utf-8 -*-
"""回测数据准备：拉全市场日线 OHLCV（开/高/低/收/量），供技术形态回测用。

背景（2026-10-24 左总）：
    要回测"什么 K 线形态次日容易大涨/逼近涨停"。
    现有 `src/工具/kline.py` 的缓存**只存了收盘价**（[(date, close)]），算不了量能、
    振幅、实体、缺口 —— 所以单独拉一份带量的数据，**不覆盖现有缓存**。

数据源：新浪 `CN_MarketDataService.getKLineData`（现有工具实测可用，返回 open/high/low/close/volume）。
        本地 stockdb（:7899）更快，但需要那个服务在跑，本次未启动，故走网络。

输出：回测/.ohlcv/{code}.json  →  [{"d":"2026-05-06","o":1.0,"h":1.1,"l":0.98,"c":1.05,"v":12345}, ...]
      已存在且满足天数要求的直接跳过（断点续传）。

用法：python 工具/回测_拉OHLCV.py [--limit 1500] [--concurrency 4] [--days 260]
"""
import argparse
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "回测", ".ohlcv")
CACHE_DIR = os.path.join(ROOT, "日志", ".kline_cache")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://finance.sina.com.cn/"}


def _sym(code: str) -> str:
    return ("sh" if code.startswith(("6", "9")) else "sz") + code


def fetch_one(code: str, days: int) -> list:
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
           f"?symbol={_sym(code)}&scale=240&datalen={days}")
    req = urllib.request.Request(url, headers=UA)
    raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
    d = json.loads(raw)
    if not isinstance(d, list):
        return []
    out = []
    for x in d:
        try:
            out.append({
                "d": str(x["day"])[:10],
                "o": float(x["open"]), "h": float(x["high"]),
                "l": float(x["low"]),  "c": float(x["close"]),
                "v": float(x["volume"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="最多拉多少只（0=全部）")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--days", type=int, default=260)
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    # 代码池：用系统实际跟踪的票（日志/.kline_cache 里的文件名即代码）
    codes = sorted(f[:-5] for f in os.listdir(CACHE_DIR) if f.endswith(".json"))
    if args.limit:
        codes = codes[: args.limit]
    print(f"目标 {len(codes)} 只，并发 {args.concurrency}，每只 {args.days} 天", flush=True)

    ok = skip = fail = 0
    t0 = time.time()
    todo = []
    for c in codes:
        p = os.path.join(OUT_DIR, f"{c}.json")
        if os.path.exists(p) and os.path.getsize(p) > 500:
            try:
                if len(json.load(open(p, encoding="utf-8"))) >= args.days - 40:
                    skip += 1
                    continue
            except Exception:
                pass
        todo.append(c)
    print(f"已有缓存 {skip} 只，需拉 {len(todo)} 只", flush=True)

    def work(code):
        try:
            time.sleep(0.05)          # 轻微让步，降低被限流概率
            rows = fetch_one(code, args.days)
            if not rows:
                return code, 0
            p = os.path.join(OUT_DIR, f"{code}.json")
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, p)
            return code, len(rows)
        except Exception:
            return code, 0

    with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = {ex.submit(work, c): c for c in todo}
        for i, fu in enumerate(as_completed(futs), 1):
            _, n = fu.result()
            if n:
                ok += 1
            else:
                fail += 1
            if i % 200 == 0:
                el = time.time() - t0
                print(f"  进度 {i}/{len(todo)}  成功{ok} 失败{fail}  用时{el:.0f}s", flush=True)

    el = time.time() - t0
    print(f"\n完成：成功 {ok}，跳过(已有) {skip}，失败 {fail}，用时 {el:.0f}s", flush=True)
    print(f"输出目录：{OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
