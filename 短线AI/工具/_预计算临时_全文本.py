# -*- coding: utf-8 -*-
"""临时：按 01_消息_<day>.json 的 i 顺序，从库里取更长的正文（默认 400 字）出 7 个批次文件。
纯读，不调 AI，不改任何源码。用法：python 工具/_预计算临时_全文本.py 2026-10-19 [批次大小]
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src" / "配置" / "_pre_input"
DAY = sys.argv[1]
SIZE = int(sys.argv[2]) if len(sys.argv) > 2 else 100
CHARS = 400

src = json.loads((OUT / f"01_消息_{DAY}.json").read_text(encoding="utf-8"))
items = src["items"]
ids = [str(it["id"]) for it in items]

con = sqlite3.connect(str(ROOT / "src" / "存储" / "ashare_news.db"))
rows = {}
for chunk_start in range(0, len(ids), 500):
    part = ids[chunk_start:chunk_start + 500]
    q = "SELECT id,title,content FROM news_items WHERE id IN (%s)" % ",".join("?" * len(part))
    for _id, title, content in con.execute(q, part):
        rows[_id] = (title or "", content or "")
con.close()

lines, n = [], 0
for b in range(0, len(items), SIZE):
    batch = items[b:b + SIZE]
    out = []
    for it in batch:
        _id = str(it["id"])
        title, content = rows.get(_id, (it["title"], it["snippet"]))
        body = (content or "").replace("\n", " ")[:CHARS]
        out.append(f"[{it['i']}] id={_id} {it['tier']}·{it['imp']}｜{title[:60]}｜{body}")
    n += 1
    p = OUT / f"01_批次_{DAY}_b{n}_{b}-{b+len(batch)-1}.txt"
    p.write_text("\n".join(out), encoding="utf-8")
print(f"共 {len(items)} 条 → {n} 个批次文件，正文上限 {CHARS} 字")
