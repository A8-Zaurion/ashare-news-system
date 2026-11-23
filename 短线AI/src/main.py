"""
A-Share News System — 主入口。

用法: python -m src.main
"""

import sys
import signal
import asyncio
from pathlib import Path

_project_root = Path(__file__).parent.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))


async def run_once():
    """单次测试运行 — 验证所有抓取器。"""
    from src.工具.logging_config import setup_logging
    setup_logging()

    from src.采集.scrapers.registry import ScraperRegistry
    from src.采集.pipeline.normalizer import normalize
    from src.采集.pipeline.enricher import enrich
    from src.存储.database import get_sessionmaker, get_engine
    from src.存储 import repository as repo
    from src.采集.pipeline import dedup

    print("=" * 60)
    print("  A-Share News — 单次测试运行")
    print("=" * 60)

    # 初始化数据库
    engine = get_engine()
    from src.存储.models import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print("DB ready")

    # 创建抓取器
    registry = ScraperRegistry()
    scrapers = registry.create_all()
    print(f"Scrapers: {len(scrapers)} ({[s.source_id for s in scrapers]})")

    sm = get_sessionmaker()
    total_new = 0

    for scraper in scrapers:
        print(f"\n--- {scraper.source_name} ({scraper.source_id}) ---")
        try:
            items = await scraper.run()
            print(f"  Fetched: {len(items)} items")

            new_count = 0
            async with sm() as session:
                for item in items:
                    item = normalize(item)
                    if item is None:
                        continue
                    item = enrich(item)
                    if item is None:
                        continue  # v2.7.30 平庸消息硬拦截
                    try:
                        news_id, is_new, _ = await dedup.deduplicate(session, item)
                        if is_new:
                            new_count += 1
                    except Exception as e:
                        print(f"  Dedup error: {e}")
                        pass

                await session.commit()
                total_new += new_count
                print(f"  New: {new_count} (after dedup)")
        except Exception as e:
            print(f"  ERROR: {e}")

    print(f"\n=== Total new items this run: {total_new} ===")

    # 查询展示
    async with sm() as session:
        items = await repo.list_news(session, limit=10)
        print(f"\nLatest 10 news in DB:")
        for item in items:
            print(f"  [{item.source_id}] {item.title[:60]} (importance={item.importance})")

    await engine.dispose()
    from src.工具.http_client import close_client
    await close_client()
    print("\nDone.")


async def main_loop():
    """主循环 — API + 调度器。"""
    import sys as _sys
    if _sys.platform == "win32":
        _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from src.工具.logging_config import setup_logging, get_logger
    setup_logging()
    logger = get_logger(__name__)

    from src.存储.database import get_engine, get_sessionmaker
    from src.存储.models import Base
    from src.采集.scrapers.registry import ScraperRegistry
    from src.调度.orchestrator import Orchestrator
    from src.展示.api.server import create_app
    from src.配置.settings import settings
    import uvicorn
    import socket as _socket

    # 🔴 v2.10.106（2026-10-20）：**单实例保护** —— 先抢端口，抢不到立刻退出。
    #   今晚实测到"僵尸实例"：进程活着、8000 根本没监听、却还在抓消息刷接口（PID 33652）。
    #   根因：原来先 `orchestrator.start()` 再让 uvicorn 绑端口 —— 端口被占时 uvicorn 只报错，
    #   调度器早已在跑 ⇒ watchdog 每 10 分钟"不通→拉起"再叠一个 ⇒ 越积越多。
    #   现在端口占不到就直接返回（退出码 0，调度器一行都不跑）。
    _probe = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        _probe.bind((settings.API_HOST, settings.API_PORT))
    except OSError as _e:
        _probe.close()
        logger.error(
            f"端口 {settings.API_PORT} 已被占用（{_e}）→ 本实例直接退出，不启动调度/抓取"
        )
        return
    _probe.close()

    # 数据库初始化
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 自动加 tier 列（如果不存在）
        try:
            await conn.run_sync(lambda c: c.exec_driver_sql(
                "ALTER TABLE news_items ADD COLUMN tier VARCHAR(4)"
            ))
        except Exception:
            pass  # 已存在则忽略
    logger.info("Database ready")

    # 加载股票名称库
    from src.工具.stock_names import load_stock_names
    count = await load_stock_names()
    logger.info(f"Stock names loaded: {count}")

    # 预加载板块成分股（v2.10.111：只读同花顺本地文件，零外部请求、零申万）
    try:
        from src.工具 import sector_constituents
        _n_sectors = sector_constituents.load_from_local()
        logger.info(f"板块成分股缓存预加载: {_n_sectors} 个板块")
    except Exception as _e:
        logger.warning(f"板块成分股缓存预加载失败(不影响启动): {_e}")

    # 抓取器
    registry = ScraperRegistry()
    scrapers = registry.create_all()
    logger.info(f"Scrapers: {[s.source_id for s in scrapers]}")

    # 调度器
    orchestrator = Orchestrator(registry)
    orchestrator.start()

    # API
    app = create_app()
    config = uvicorn.Config(app, host=settings.API_HOST, port=settings.API_PORT, log_level="info")
    server = uvicorn.Server(config)

    logger.info(f"API: http://localhost:{settings.API_PORT}")
    logger.info(f"API Docs: http://localhost:{settings.API_PORT}/docs")

    await server.serve()
    from src.工具.http_client import close_client
    await close_client()


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true", help="Run once and exit")
    args = p.parse_args()

    if args.once:
        asyncio.run(run_once())
    else:
        asyncio.run(main_loop())
