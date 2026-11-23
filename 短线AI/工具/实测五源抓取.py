# -*- coding: utf-8 -*-
"""实测 5 个已启用源的抓取效果（纯抓取，不用任何 AI/DeepSeek）。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.getcwd())

from src.采集.scrapers.registry import ScraperRegistry  # noqa: E402


async def main():
    reg = ScraperRegistry()
    scrapers = reg.create_all()
    print(f"启用源 {len(scrapers)} 个：{[s.source_id for s in scrapers]}\n")
    total = 0
    for sc in scrapers:
        t0 = time.time()
        try:
            items = await sc.run()
            dt = time.time() - t0
            total += len(items)
            print(f"[{sc.source_id:<13}] {sc.source_name:<12} {len(items):>3} 条   {dt:>5.1f}s")
            for it in items[:3]:
                ts = it.published_at.strftime("%m-%d %H:%M") if it.published_at else "?"
                print(f"      {ts}  {(it.title or '')[:58]}")
        except Exception as e:
            print(f"[{sc.source_id:<13}] ❌ {type(e).__name__} {e}")
        print()
    print(f"合计抓取 {total} 条")


if __name__ == "__main__":
    asyncio.run(main())
