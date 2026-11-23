"""实测各源的「深翻页回溯」能力（v2.9.56）。

用法：
    python 工具/实测深翻页.py              # 全部启用源，目标 = 48 小时前
    python 工具/实测深翻页.py --hours 24

做两件事：
  ① 走查 deep_until / deep_max_pages 是否生效（翻到目标时间即停）；
  ② 报告每源抓到多少条、最早/最晚时间、耗时 —— 用于评估「盘前补全」要多久。
"""

import argparse
import asyncio
import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.采集.scrapers.registry import ScraperRegistry  # noqa: E402
from src.工具.shared import BEIJING_TZ  # noqa: E402

PAGE_CAP = {"sina": 180, "cls": 60, "eastmoney": 60, "ths": 60, "wallstreetcn": 60}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=48, help="回溯小时数（默认 48）")
    ap.add_argument("--cap", type=int, default=0, help="覆盖页数上限（默认按源内置）")
    args = ap.parse_args()

    target = datetime.now(BEIJING_TZ) - timedelta(hours=args.hours)
    print(f"目标时间（翻到即停）：{target:%Y-%m-%d %H:%M}　回溯 {args.hours} 小时\n")
    head = f"{'源':<14}{'原始':>6}{'解析':>6}{'最早':>16}{'最晚':>16}{'耗时':>9}"
    print(head)
    print("-" * len(head))

    total_pages = {}
    for sc in ScraperRegistry().create_all():
        cap = args.cap or PAGE_CAP.get(sc.source_id, 60)
        sc.deep_until = target
        sc.deep_max_pages = cap
        t0 = time.time()
        try:
            raws = await sc.fetch()
        except Exception as e:
            print(f"{sc.source_id:<14}  ❌ {type(e).__name__}: {e}")
            sc.deep_until, sc.deep_max_pages = None, 0
            continue
        dt = time.time() - t0
        items = [it for it in (sc.parse(r) for r in raws) if it]
        ts = sorted(i.published_at for i in items if i.published_at)
        lo = ts[0].strftime("%m-%d %H:%M") if ts else "-"
        hi = ts[-1].strftime("%m-%d %H:%M") if ts else "-"
        print(f"{sc.source_id:<14}{len(raws):>6}{len(items):>6}{lo:>16}{hi:>16}{dt:>8.1f}s")
        total_pages[sc.source_id] = (cap, len(raws))
        sc.deep_until, sc.deep_max_pages = None, 0

    print()
    print("页数上限（不是实际页数，实际翻到目标时间即停）：")
    for k, (cap, n) in total_pages.items():
        print(f"  {k:<14} 上限 {cap:>3} 页 × 20 条 = {cap * 20:>5} 条容量，本次拿到 {n} 条")


if __name__ == "__main__":
    asyncio.run(main())
