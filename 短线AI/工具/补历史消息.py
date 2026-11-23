"""把消息源能回溯的历史消息「挖」回库（v2.9.57）。

背景：回测样本太少。各源接口的回溯能力差别很大，本脚本用统一入口把
      「能挖回来的」全部挖进 `src/存储/ashare_news.db`。

设计要点：
  · **复用生产链路**：走 `Orchestrator._poll_source(scraper, catchup=True)`
    → normalize → enrich → classify(档位) → simhash → dedup → upsert，
    所以入库的消息与实时抓取的**完全同构**（同一套档位/标签/去重规则）。
  · **不写死目标时间**：`--until` 指定挖到哪一天，`--days` 指定往前挖几天。
  · **可重复跑**：唯一约束 (source_id, source_item_id) + 同源去重 → 重跑不产生重复。
  · **只翻缺的那段（v2.9.57）**：库内已有该源数据时，自动把起点设成"库内最早一条"
    （`deep_start_ts`，仅 cls 支持）→ 补 3 个月历史不再把已有的大半年重翻一遍。
  · ⚠️ **建议先停服务再跑**（`_poll_source` 逐条 flush，长时间持 SQLite 写锁，
    与常规轮询并发会 `database is locked`）。它自己会打印进度。

用法：
    python 工具/补历史消息.py --source cls  --until 2025-12-26    # 挖到指定日期（往前 3 个月）
    python 工具/补历史消息.py --source all  --days 14             # 各源往前 14 天
    python 工具/补历史消息.py --source sina --days 7 --cap 200     # 手动定页数上限
"""

import argparse
import asyncio
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.采集.scrapers.registry import ScraperRegistry  # noqa: E402
from src.配置.settings import settings  # noqa: E402
from src.调度.orchestrator import Orchestrator  # noqa: E402
from src.工具.shared import BEIJING_TZ  # noqa: E402

# 每源「每天大约多少页」（20 条/页）—— 只用来估页数上限，翻到目标时间会自动停
PAGES_PER_DAY = {
    "cls": 40,           # 财联社一天 500~800 条
    "sina": 25,          # 新浪 A股频道一天 400~500 条
    "wallstreetcn": 15,
    "eastmoney": 15,
    "ths": 15,
}


def db_oldest_ts(source_id: str) -> int | None:
    """库内该源**最早一条**消息的 unix 秒 —— 用来当"从这里往前翻"的起点。"""
    try:
        path = settings.DATABASE_URL.split("///", 1)[-1]
        con = sqlite3.connect(path, timeout=30)
        row = con.execute(
            "select min(published_at) from news_items where source_id=?", (source_id,)
        ).fetchone()
        con.close()
        if not row or not row[0]:
            return None
        t = datetime.strptime(str(row[0])[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING_TZ)
        return int(t.timestamp())
    except Exception:
        return None


async def run_one(orch: Orchestrator, scraper, target: datetime, cap: int) -> None:
    days = max(1, int((datetime.now(BEIJING_TZ) - target).total_seconds() // 86400))

    # v2.9.57 起点优化：库里已有这段时（如 cls 已有 6 个月），只从"已有最早一条"往前翻；
    #   否则要把已有的大半年**重新翻一遍**（实测多花 2/3 的请求）。目前仅 cls 支持该游标。
    start_ts = None
    oldest = db_oldest_ts(scraper.source_id)
    if oldest and datetime.fromtimestamp(oldest, tz=BEIJING_TZ) > target:
        start_ts = oldest + 60  # +60s 覆盖边界

    print(f"\n{'=' * 78}")
    print(f"→ {scraper.source_id}（{scraper.source_name}）"
          f"　目标 {target:%Y-%m-%d %H:%M}　回溯 {days} 天　页上限 {cap}")
    if start_ts:
        print(f"　起点（库内最早）{datetime.fromtimestamp(start_ts, tz=BEIJING_TZ):%Y-%m-%d %H:%M}"
              f" → 只翻缺的那段")
    else:
        print("　起点：现在（从头翻）")
    print("=" * 78)
    scraper.deep_until = target
    scraper.deep_max_pages = cap
    scraper.deep_start_ts = start_ts          # 仅 cls 读它；其余源忽略
    # 🔴 关键：normalize 默认「追补只收 48 小时」→ 不放开这条，挖回来的历史消息会被全部丢掉
    scraper.backfill_max_age = int((datetime.now(BEIJING_TZ) - target).total_seconds()) + 86400
    t0 = time.time()
    try:
        await orch._poll_source(scraper, catchup=True)
        print(f"\n  ✅ {scraper.source_id} 完成，用时 {time.time() - t0:.0f}s")
    except Exception as e:
        print(f"\n  ❌ {scraper.source_id} 失败：{type(e).__name__}: {e}")
    finally:
        try:
            scraper.deep_until = None
            scraper.deep_max_pages = 0
            scraper.deep_start_ts = None
            scraper.backfill_max_age = None
        except Exception:
            pass


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="all",
                    help="cls / sina / eastmoney / ths / wallstreetcn / all")
    ap.add_argument("--days", type=int, default=14, help="往前挖几天（默认 14）")
    ap.add_argument("--until", default=None, help="挖到哪天 YYYY-MM-DD（优先于 --days）")
    ap.add_argument("--cap", type=int, default=0, help="页数上限（默认按天数估算）")
    args = ap.parse_args()

    now = datetime.now(BEIJING_TZ)
    if args.until:
        target = datetime.strptime(args.until, "%Y-%m-%d").replace(
            hour=0, minute=0, tzinfo=BEIJING_TZ)
    else:
        target = now - timedelta(days=args.days)

    reg = ScraperRegistry()
    scrapers = reg.create_all()
    if args.source != "all":
        scrapers = [s for s in scrapers if s.source_id == args.source]
    if not scrapers:
        # v2.9.58（2026-10-11）：允许回填「生产里未启用」的源（cninfo/lhb 在 sources.yaml 是
        #   enabled:false，但它们**按日期可回溯长历史**，而媒体源（sina/ths/东财/见闻）接口只留
        #   近 1~2 个月）→ 直接从注册表实例化用于回填；**不改 sources.yaml、不影响生产轮询**。
        from src.采集.scrapers.registry import _BUILTIN_SCRAPERS
        _cls = _BUILTIN_SCRAPERS.get(args.source)
        if _cls is not None:
            scrapers = [_cls()]
            print(f"ℹ️ {args.source} 未在 sources.yaml 启用 → 直接实例化（仅用于回填）")
    if not scrapers:
        print(f"❌ 没有匹配的源：{args.source}")
        return

    orch = Orchestrator(reg)
    print(f"目标时间：{target:%Y-%m-%d %H:%M}（北京时间）")
    print(f"待挖源：{[s.source_id for s in scrapers]}")

    for sc in scrapers:
        days = max(1, int((now - target).total_seconds() // 86400))
        cap = args.cap or max(60, days * PAGES_PER_DAY.get(sc.source_id, 15))
        await run_one(orch, sc, target, cap)

    print("\n全部结束。")


if __name__ == "__main__":
    asyncio.run(main())
