# -*- coding: utf-8 -*-
"""快速回填「按日期可回溯」的源（cninfo / lhb）历史消息 —— v2.9.58（2026-10-11）

背景：左总「数据太短就继续挖」—— 要让「多源确认」样本从 27 天拉长到 10 个月。
      实测：媒体源（sina/ths/东财/见闻）接口只留近 1~2 个月，**补不了历史**；
      只有 **cninfo（公告）** 与 **lhb（龙虎榜）** 按日期可回溯 → 补这两个。

为什么不走 `补历史消息.py`（`_poll_source` 全链路）：
      实测 17 分钟才处理 274 条 —— 瓶颈在 enrich（jieba 分词/名称匹配）+ 跨源 simhash 去重，
      回填上千条会跑到几十分钟甚至卡死。而诊断**只需要** `stock:` 标签 + published_at，
      这些 scraper 的 parse() **本来就产出** → 直接入库即可，跳过 normalize/enrich/classify/dedup。

与生产同构性说明（**重要**）：
  · 本脚本入库的消息 **simhash 为空、tier 为空**，不参与生产的跨源去重/档位分级；
  · 因此**只用于回测诊断**，不应当作生产选股原料（cninfo/lhb 在 sources.yaml 本就是 enabled:false）；
  · 唯一约束 (source_id, source_item_id) 保证可重复跑不产生重复。

用法：
    python 工具/回填_快速_公告龙虎榜.py --source lhb    --until 2025-12-26
    python 工具/回填_快速_公告龙虎榜.py --source cninfo --until 2025-12-26
"""
import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.采集.scrapers.registry import _BUILTIN_SCRAPERS  # noqa: E402
from src.配置.settings import settings  # noqa: E402

BEIJING_TZ = timezone(timedelta(hours=8))

INSERT_SQL = (
    "INSERT OR IGNORE INTO news_items "
    "(id, source_id, source_item_id, title, content, url, published_at, ingested_at, "
    " simhash, tags, importance, raw_json, created_at, tier) "
    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


def db_path() -> str:
    return settings.DATABASE_URL.split("///", 1)[-1]


def db_oldest(source_id: str) -> datetime | None:
    con = sqlite3.connect(db_path(), timeout=60)
    try:
        row = con.execute(
            "SELECT min(published_at) FROM news_items WHERE source_id=?", (source_id,)
        ).fetchone()
    finally:
        con.close()
    if not row or not row[0]:
        return None
    return datetime.strptime(str(row[0])[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING_TZ)


async def run(source_id: str, until: str, chunk_days: int) -> None:
    target = datetime.strptime(until, "%Y-%m-%d").replace(hour=0, minute=0, tzinfo=BEIJING_TZ)
    cls_ = _BUILTIN_SCRAPERS.get(source_id)
    if cls_ is None:
        print(f"❌ 未知源：{source_id}（可选：{list(_BUILTIN_SCRAPERS)}）")
        return

    oldest = db_oldest(source_id)
    print(f"源 {source_id}　目标 {target:%Y-%m-%d}　库内最早 {oldest:%Y-%m-%d}" if oldest
          else f"源 {source_id}　目标 {target:%Y-%m-%d}　库内为空")

    con = sqlite3.connect(db_path(), timeout=120)
    con.execute("PRAGMA busy_timeout=120000")

    # 分段：从 target 到"库内最早"（已有段不重挖），chunk_days 天一段，逐段 fetch+入库
    seg_end = oldest if oldest else datetime.now(BEIJING_TZ)
    segs = []
    cur = target
    while cur < seg_end:
        nxt = min(cur + timedelta(days=chunk_days), seg_end)
        segs.append((cur, nxt))
        cur = nxt + timedelta(seconds=1)
    print(f"分 {len(segs)} 段（每段 {chunk_days} 天），起 {target:%Y-%m-%d} → 止 {seg_end:%Y-%m-%d}")

    total_new = 0
    t_all = time.time()
    for i, (sf, st) in enumerate(segs, 1):
        sc = cls_()
        sc.deep_until = sf            # scraper 从 sf 往 now 翻…
        sc.deep_start_ts = int(st.timestamp())   # …但跳过 >= st 的日期（即只取 [sf, st)）
        t0 = time.time()
        try:
            items = await sc.run()
        except Exception as e:
            print(f"  [{i}/{len(segs)}] {sf:%Y-%m-%d} fetch 失败：{type(e).__name__}: {e}")
            continue
        now = datetime.now(BEIJING_TZ).replace(tzinfo=None)
        rows = []
        for it in items:
            if it is None or not it.published_at:
                continue
            rows.append((
                str(uuid.uuid4()), it.source_id, str(it.source_item_id),
                (it.title or "")[:300], (it.content or "")[:2000], it.url,
                it.published_at.replace(tzinfo=None), now,
                None, json.dumps(it.tags or [], ensure_ascii=False), int(it.importance or 5),
                None, now, None,
            ))
        n0 = con.execute("SELECT COUNT(*) FROM news_items WHERE source_id=?", (source_id,)).fetchone()[0]
        if rows:
            con.executemany(INSERT_SQL, rows)
            con.commit()
        n1 = con.execute("SELECT COUNT(*) FROM news_items WHERE source_id=?", (source_id,)).fetchone()[0]
        total_new += (n1 - n0)
        print(f"  [{i}/{len(segs)}] {sf:%Y-%m-%d}~{st:%Y-%m-%d}  取回 {len(rows)}  新增 {n1-n0}  "
              f"（{time.time()-t0:.0f}s）", flush=True)

    con.close()
    print(f"\n✅ {source_id} 完成：新增 {total_new} 条，总用时 {time.time()-t_all:.0f}s")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="cninfo / lhb")
    ap.add_argument("--until", required=True, help="挖到哪天 YYYY-MM-DD（往前）")
    ap.add_argument("--chunk", type=int, default=15, help="每段天数（默认 15）")
    args = ap.parse_args()
    asyncio.run(run(args.source, args.until, args.chunk))


if __name__ == "__main__":
    main()
