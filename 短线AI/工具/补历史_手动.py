# -*- coding: utf-8 -*-
"""手动补历史消息（深翻页），用于"服务没开机导致某段缺口"的补救。

背景（2026-11-01 22:20 左总"现在不能补以前的吗"）：
  系统在**休市日不跑深翻页补全**（`catchup_plan` 休市日返回 deep=False，只浅抓 1 轮）。
  但周日白天服务不在线，源站列表页还是有的 → 可以手动翻回来。
  盘前 8:35 那次补全只补"最新入库 → 现在"的空档，**不重补已经过去的历史缺口**。

能力边界（必须如实）：
  · 只能补**源站还留着的页**（新浪 roll 约 55~180 页、每页 20 条 ≈ 1100~3600 条，覆盖 1~3 天）
  · 更早的补不到——源站服务器上已经翻不到那一页了

做法：对指定源设 `deep_until` + `deep_max_pages` → `scraper.run()` 深翻页
      → normalize(allow_older) → enrich → deduplicate（复用生产同一条链路，避免重复/脏数据）

⚠️ 服务在跑时会抢 SQLite 写锁，可能报 `database is locked`。脚本对每条单独 try，
   失败的跳过不影响其它条。

用法：
  python 工具/补历史_手动.py --sources sina,cls,jin10 --until "2026-11-01 00:00" --pages 60
  python 工具/补历史_手动.py --sources sina --until "2026-11-01 00:00" --pages 60 --dry
"""
import argparse
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True, help="逗号分隔，如 sina,cls,jin10")
    ap.add_argument("--until", required=True, help='翻到这天为止，如 "2026-11-01 00:00"')
    ap.add_argument("--pages", type=int, default=60)
    ap.add_argument("--dry", action="store_true", help="只抓不入库")
    args = ap.parse_args()

    from src.采集.scrapers.registry import ScraperRegistry
    from src.采集.pipeline.normalizer import normalize
    from src.采集.pipeline.enricher import enrich
    from src.采集.pipeline.dedup import deduplicate
    from src.存储.database import get_sessionmaker

    # enrich 依赖股票名称库 + 板块成分股缓存（与 main.py 启动流程一致）
    try:
        from src.工具.stock_names import load_stock_names
        n = await load_stock_names()
        print(f"股票名称库: {n} 只", flush=True)
    except Exception as e:
        print(f"[!] 名称库加载失败（enrich 可能漏板块）: {type(e).__name__} {e}", flush=True)
    try:
        from src.工具 import sector_constituents
        ns = sector_constituents.load_from_local()
        print(f"板块成分股: {ns} 个板块", flush=True)
    except Exception as e:
        print(f"[!] 板块缓存加载失败: {type(e).__name__} {e}", flush=True)

    wanted = [s.strip() for s in args.sources.split(",") if s.strip()]
    scrapers = [s for s in ScraperRegistry().create_all() if s.source_id in wanted]
    if not scrapers:
        print(f"没找到源：{wanted}")
        return
    print(f"目标源：{[s.source_id for s in scrapers]}  until={args.until}  pages={args.pages}"
          f"  dry={args.dry}\n", flush=True)

    sm = get_sessionmaker()
    grand_new = grand_dup = grand_fail = 0

    for sc in scrapers:
        sid = sc.source_id
        try:
            # 🔴 deep_until 必须是**北京时区 datetime**（sina.py:42 直接参与比较），
            #    传字符串会报 "'<=' not supported between datetime and str"。
            from datetime import datetime, timedelta, timezone
            sc.deep_until = datetime.strptime(args.until, "%Y-%m-%d %H:%M").replace(
                tzinfo=timezone(timedelta(hours=8)))
            # sina 页数多（每页 20 条、要翻很久），与 orchestrator 一致给 180
            sc.deep_max_pages = 180 if sid == "sina" else args.pages
        except Exception as e:
            print(f"[!] 设置深翻页失败: {type(e).__name__} {e}", flush=True)
        try:
            items = await sc.run()
        except Exception as e:
            print(f"[{sid}] 抓取失败: {type(e).__name__} {e}", flush=True)
            continue
        print(f"[{sid}] 抓到 {len(items) if items else 0} 条", flush=True)
        if not items:
            continue
        if args.dry:
            for it in items[:5]:
                t = getattr(it, "title", "") or (it.get("title") if isinstance(it, dict) else "")
                print(f"    样例: {str(t)[:50]}", flush=True)
            continue

        new_n = dup_n = fail_n = 0
        async with sm() as session:
            for it in items:
                try:
                    item = normalize(it, allow_older=True)
                    if item is None:
                        continue
                    item = enrich(item)
                    if item is None:
                        continue
                    _nid, is_new, _ = await deduplicate(session, item)
                    if is_new:
                        new_n += 1
                    else:
                        dup_n += 1
                except Exception as e:
                    fail_n += 1
                    if fail_n <= 2:
                        print(f"    [!] 单条失败: {type(e).__name__} {e}", flush=True)
            try:
                await session.commit()
            except Exception as e:
                print(f"[{sid}] commit 失败: {type(e).__name__} {e}", flush=True)
                try:
                    await session.rollback()
                except Exception:
                    pass
        print(f"[{sid}] 新增 {new_n} / 重复 {dup_n} / 失败 {fail_n}", flush=True)
        grand_new += new_n; grand_dup += dup_n; grand_fail += fail_n

    print(f"\n合计：新增 {grand_new} 条 / 重复 {grand_dup} / 失败 {grand_fail}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
