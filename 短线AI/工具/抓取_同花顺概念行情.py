# -*- coding: utf-8 -*-
"""抓同花顺**概念板块**行情（板块 → 涨跌幅/排名/涨跌家数/资金流）。

## 为什么
2026-10-21 左总：板块**只有同花顺的「行业板块」和「概念板块」两类**（与手机版同花顺一致），
不许再出现申万三级。行业 90 个已有（`ths_components.json` / `ths_sectors.json`），
**概念板块此前完全空白**。

## 数据来源（都是同花顺官方口径，不是自己算）
- 清单：akshare `stock_board_concept_name_ths()` → 375 条（name + code）
- 行情：akshare `stock_board_concept_info_ths(symbol=名称)` → 板块涨幅 / 涨幅排名 N/390 /
        涨跌家数 / 资金净流入 / 成交额 / 今开昨收最高最低

## 产出
`src/配置/ths_concepts.json`
  {"updated_at": "...", "total": 390, "concepts": {"阿尔茨海默概念": {"code":"308614","pct":0.43,...}}}

## 频率
盘中每 3~5 分钟可刷一轮（全量约 3.4 分钟）；盘后跑一次即可。
⚠️ 逐个请求，每个之间随机休眠 0.3~0.6 秒（防限流），实测 8/8 成功。

用法：
    python 工具/抓取_同花顺概念行情.py            # 全量
    python 工具/抓取_同花顺概念行情.py --limit 60 # 只抓前 60（试跑）
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 🔴 v2.10.118：重定向到文件时 stdout 默认 GBK ⇒ 末尾 print("✅…") 抛 UnicodeEncodeError，
#   数据其实已落盘但进程非零退出，看门狗 fail_count 会累加（`日志/概念行情.log` 已实际发生）。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
OUT = os.path.join(BASE, "src", "配置", "ths_concepts.json")


def _f(v):
    """'0.43%' / '1,259.63' / '--' → float"""
    try:
        s = str(v).replace("%", "").replace(",", "").strip()
        return float(s)
    except Exception:
        return None


def _int(v):
    """'87/390' → 87"""
    try:
        return int(str(v).split("/")[0].strip())
    except Exception:
        return None


def fetch_one(name: str) -> dict | None:
    import akshare as ak
    try:
        df = ak.stock_board_concept_info_ths(symbol=name)
        kv = dict(zip(df["项目"], df["值"]))
    except Exception:
        return None
    rank_raw = kv.get("涨幅排名")
    total = None
    try:
        total = int(str(rank_raw).split("/")[1])
    except Exception:
        pass
    up = down = None
    try:
        a, b = str(kv.get("涨跌家数") or "").split("/")
        up, down = int(a), int(b)
    except Exception:
        pass
    return {
        "pct": _f(kv.get("板块涨幅")),
        "rank": _int(rank_raw),
        "rank_total": total,
        "up": up, "down": down,
        "net_in": _f(kv.get("资金净流入(亿)")),
        "amount": _f(kv.get("成交额(亿)")),
        "open": _f(kv.get("今开")),
        "pre": _f(kv.get("昨收")),
        "high": _f(kv.get("最高")),
        "low": _f(kv.get("最低")),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只抓前 N 个（试跑用）")
    args = ap.parse_args()

    import akshare as ak
    t0 = time.time()
    df = ak.stock_board_concept_name_ths()
    items = [(str(r["name"]).strip(), str(r["code"]).strip()) for _, r in df.iterrows()]
    if args.limit:
        items = items[: args.limit]
    print(f"同花顺概念板块：{len(items)} 个（清单 {len(df)} 条）", flush=True)

    out: dict[str, dict] = {}
    fail = []
    for i, (name, code) in enumerate(items, 1):
        d = fetch_one(name)
        if d is None:
            fail.append(name)
        else:
            d["code"] = code
            out[name] = d
        if i % 40 == 0 or i == len(items):
            print(f"  {i}/{len(items)} 成功 {len(out)} 失败 {len(fail)} "
                  f"已用 {time.time()-t0:.0f}s", flush=True)
        time.sleep(random.uniform(0.3, 0.6))

    # 排名按涨幅重排（同花顺 rank 就是涨幅排名，这里只做兜底）
    payload = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": "akshare stock_board_concept_info_ths（同花顺）",
        "total": len(out),
        "concepts": out,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, OUT)            # 原子替换，避免读到半截文件

    ranked = sorted(out.items(), key=lambda kv: -(kv[1].get("pct") or -999))
    print(f"\n✅ 已写入 {OUT}｜{len(out)} 个概念，耗时 {time.time()-t0:.0f}s")
    if fail:
        print(f"⚠️ 失败 {len(fail)}: {fail[:8]}")
    print("涨幅前 8：")
    for n, v in ranked[:8]:
        print(f"  {n:<16} {v.get('pct')}%  排名 {v.get('rank')}/{v.get('rank_total')}  "
              f"涨跌家数 {v.get('up')}/{v.get('down')}  资金净流入 {v.get('net_in')}亿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
