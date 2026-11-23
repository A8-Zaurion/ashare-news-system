# -*- coding: utf-8 -*-
"""消息源有效性评估（纯读库 + 初筛记录，零 AI 调用）。

回答左总的问题：「所有消息源都有用吗？」—— 按源统计：
  · 隔夜窗口消息量（该源实际产出）
  · 进初筛数 / 初筛通过率（利好强度够不够）
  · 进深筛数 / 深筛通过率
  · 时效性（被时间过滤拦掉的比例，需配合验证脚本）

用法：python 工具/评估_源有效性.py [窗口起始] [窗口结束]
     默认窗口 = 今日隔夜窗口（上一交易日 15:00 → 今日 09:00）；也可自定义。
"""
import json
import os
import sqlite3
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "src/存储/ashare_news.db")
CFG = os.path.join(ROOT, "src/配置")


def load_ids(name: str) -> set[str]:
    p = os.path.join(CFG, name)
    if not os.path.exists(p):
        return set()
    try:
        return set(json.load(open(p, encoding="utf-8")).get("ids") or [])
    except Exception:
        return set()


def main():
    start = sys.argv[1] if len(sys.argv) > 1 else "2026-10-13 15:00:00"
    end = sys.argv[2] if len(sys.argv) > 2 else "2026-10-14 09:00:00"

    fill = load_ids(".filtered_news.json")
    deep = load_ids(".deep_filtered_news.json")

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "select id, source_id, title, tier, published_at from news_items "
        "where published_at >= ? and published_at <= ?", (start, end)).fetchall()
    c.close()

    tot, f_cnt, d_cnt = Counter(), Counter(), Counter()
    for r in rows:
        s = r["source_id"]
        tot[s] += 1
        if r["id"] in fill:
            f_cnt[s] += 1
        if r["id"] in deep:
            d_cnt[s] += 1

    print(f"窗口：{start}  →  {end}")
    print(f"窗口内消息总量：{len(rows)}  ｜  进初筛 {len(fill)}  ｜  进深筛 {len(deep)}")
    print("-" * 78)
    print(f"{'源':<14}{'窗口量':>7}{'进初筛':>7}{'初筛率':>9}{'进深筛':>7}{'深筛率':>9}")
    print("-" * 78)
    for s, n in tot.most_common():
        fr = 100 * f_cnt[s] / n if n else 0
        dr = 100 * d_cnt[s] / n if n else 0
        print(f"{s:<14}{n:>7}{f_cnt[s]:>7}{fr:>8.1f}%{d_cnt[s]:>7}{dr:>8.1f}%")
    print("-" * 78)


if __name__ == "__main__":
    main()
