# -*- coding: utf-8 -*-
"""加源入库效果验证（纯读，不写库；零 AI 调用）。

对每个启用的源跑一遍「抓取 → normalize(时间过滤) → enrich(含平庸拦截)」，
统计各源真正能入库的条数，并列出通过样本。

用法：python 工具/验证_加源入库.py [source_id ...]
"""
import asyncio
import os
import sys

sys.path.insert(0, os.getcwd())

from src.采集.scrapers.registry import ScraperRegistry  # noqa: E402
from src.采集.pipeline.normalizer import normalize     # noqa: E402
from src.采集.pipeline.enricher import enrich          # noqa: E402


async def main():
    only = set(sys.argv[1:])
    reg = ScraperRegistry()
    scrapers = [s for s in reg.create_all() if not only or s.source_id in only]
    print(f"启用源 {len(scrapers)} 个\n")
    print(f"{'源':<10}{'抓取':>6}{'通过':>6}{'时间拦':>7}{'平庸拦':>7}   通过样本")
    print("-" * 100)
    total_pass = 0
    for sc in scrapers:
        try:
            items = await sc.run()
        except Exception as e:
            print(f"{sc.source_id:<10}  ❌ {type(e).__name__}: {e}")
            continue
        n_pass = n_time = n_boring = 0
        samples = []
        for it in items:
            n = normalize(it)
            if n is None:
                n_time += 1
                continue
            e = enrich(n)
            if e is None:
                n_boring += 1
                continue
            n_pass += 1
            total_pass += 1
            if len(samples) < 3:
                ts = it.published_at.strftime("%m-%d %H:%M") if it.published_at else "?"
                samples.append(f"{ts} {(it.title or '')[:30]}")
        print(f"{sc.source_id:<10}{len(items):>6}{n_pass:>6}{n_time:>7}{n_boring:>7}   "
              + " | ".join(samples))
    print("-" * 100)
    print(f"合计入库通过：{total_pass} 条")


if __name__ == "__main__":
    asyncio.run(main())
