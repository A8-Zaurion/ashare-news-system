# -*- coding: utf-8 -*-
"""关键词筛一遍 —— 随时手动看「关键词筛选」到底筛出了什么（零 token）。

用法：
    python 工具/关键词筛一遍.py                 # 最近 1 天
    python 工具/关键词筛一遍.py 2               # 最近 2 天
    python 工具/关键词筛一遍.py 2 --all         # 连"仅正文命中"的也列出来
    python 工具/关键词筛一遍.py 2 --csv out.csv # 导出 CSV

输出：按「标题命中」优先排序，每条显示命中的词 + 来源分类。
"""
import os
import sqlite3
import sys
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from src.分析.关键词筛选 import pre_filter, stats_line, load_tables, judge  # noqa: E402

DB = os.path.join(BASE, "src", "存储", "ashare_news.db")


def main():
    days = 1
    show_all = "--all" in sys.argv
    csv_path = None
    for i, a in enumerate(sys.argv):
        if a.isdigit():
            days = int(a)
        if a == "--csv" and i + 1 < len(sys.argv):
            csv_path = sys.argv[i + 1]

    t = load_tables(force=True)
    print(f"词表：白名单 {len(t['white'])}｜黑名单 {len(t['black'])}"
          f"｜软利空 {len(t['soft'])}｜排除 {len(t['excl'])}")

    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id,source_id,title,content,published_at FROM news_items "
        "WHERE published_at >= ? ORDER BY published_at DESC", (since,)).fetchall()
    if not rows:
        print(f"（{since} 之后没有消息）")
        return

    out, st = pre_filter(rows)
    print(f"\n{stats_line(st)}\n")

    # 分级 + 按时间排序
    lines = []
    for r in out:
        j = judge(r["title"] or "", r["content"] or "")
        lines.append({
            "where": j.get("where", "body"),
            "hits": "、".join((j.get("title_hits") or j.get("hits") or [])[:3]),
            "time": str(r["published_at"])[5:16],
            "src": r["source_id"],
            "title": r["title"] or "",
            "id": r["id"],
        })
    lines.sort(key=lambda x: (x["where"] != "title", x["time"]), reverse=False)

    head = [x for x in lines if x["where"] == "title"]
    body = [x for x in lines if x["where"] != "title"]
    print(f"【标题命中 {len(head)} 条】← 这些最该看")
    for x in head:
        print(f"  {x['time']} [{x['hits'][:14]:14s}] {x['title'][:58]}")
    if show_all and body:
        print(f"\n【仅正文命中 {len(body)} 条】← 噪音较多，默认不显示")
        for x in body:
            print(f"  {x['time']} [{x['hits'][:14]:14s}] {x['title'][:58]}")

    if csv_path:
        import csv
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["时间", "级别", "命中词", "来源", "标题", "id"])
            for x in lines:
                w.writerow([x["time"], "标题命中" if x["where"] == "title" else "正文命中",
                            x["hits"], x["src"], x["title"], x["id"]])
        print(f"\n已导出 {csv_path}")


if __name__ == "__main__":
    main()
