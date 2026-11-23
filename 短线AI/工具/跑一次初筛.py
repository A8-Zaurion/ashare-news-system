# -*- coding: utf-8 -*-
"""手动跑一次全量初筛（2026-10-18）

用途：改完初筛提示词后，不用等早盘调度，手动跑一遍把结果落进
      `src/配置/.filtered_news.json`，看板立刻能读。

⚠️ 会调用生产 LLM（DeepSeek），每次约 ¥0.2。
用法：python 工具/跑一次初筛.py [天数]
     天数默认 2（往回取 N 天的消息）；传 0 = 只取隔夜窗口
"""
import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

DB = BASE / "src" / "存储" / "ashare_news.db"
BJ = timezone(timedelta(hours=8))


def load_items(days: int = 2) -> list:
    if days <= 0:
        from src.工具.trading_window import overnight_start_utc
        since = overnight_start_utc().strftime("%Y-%m-%d %H:%M:%S")
    else:
        since = (datetime.now(BJ) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute(
        "select id,title,content,source_id,published_at,importance,tier,tags,url "
        "from news_items where published_at >= ? order by published_at desc", (since,))
    rows = [dict(r) for r in cur.fetchall()]
    con.close()
    out = []
    for r in rows:
        try:
            pa = datetime.fromisoformat(str(r["published_at"]))
        except Exception:
            pa = datetime.now(BJ)
        out.append(SimpleNamespace(
            id=r["id"], title=r["title"] or "", content=r["content"] or "",
            source_id=r["source_id"] or "", published_at=pa,
            importance=r["importance"] or 5, tier=r["tier"] or "",
            tags=r["tags"] or "[]", url=r["url"] or "",
        ))
    return out, since


async def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    items, since = load_items(days)
    print(f"从 {since} 起取到 {len(items)} 条，开始全量初筛…")
    from src.分析.核心.ai_news_filter import ai_news_filter, _PROMPT_FILE, _KW_ENABLED
    print(f"  提示词={_PROMPT_FILE}｜关键词层={_KW_ENABLED}")
    picked = await ai_news_filter(items)
    print(f"初筛完成：入选 {len(picked)} 条")
    for it in picked[:20]:
        print(f"  · {(it.title or '')[:60]}")
    # 读回落盘结果
    f = BASE / "src" / "配置" / ".filtered_news.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        print(f"\n落盘：date={d.get('date')} 条数={len(d.get('ids') or [])} "
              f"档位={ {k: sum(1 for v in (d.get('tiers') or {}).values() if v == k) for k in ('high','mid','low')} }")


if __name__ == "__main__":
    asyncio.run(main())
