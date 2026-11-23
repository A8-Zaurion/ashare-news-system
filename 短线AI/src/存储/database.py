"""
异步数据库引擎和会话工厂 — 自动适配 SQLite 和 PostgreSQL。
SQLite 写串行化：asyncio.Lock 确保同一时间只有一个协程在写。
"""

import asyncio

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
    AsyncEngine,
)

from src.配置.settings import settings


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None

# SQLite 写锁：并发抓取器多但 SQLite 同一时间只允许一个 writer
_write_lock: asyncio.Lock | None = None


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def get_write_lock() -> asyncio.Lock:
    """获取 SQLite 写锁，确保并发写入串行化。仅 SQLite 时生效。"""
    global _write_lock
    if _write_lock is None:
        _write_lock = asyncio.Lock()
    return _write_lock


def get_engine() -> AsyncEngine:
    """获取或创建异步数据库引擎（单例）。"""
    global _engine
    if _engine is None:
        # v2.10.42（2026-10-17）：**3+2=5 太小** —— 今天被 52 源抓取 + 看板 `/news?limit=5000`
        #   同时打满，报 `QueuePool limit of size 3 overflow 2 reached, timeout 30s`
        #   ⇒ 全站请求超时、抓取任务全 ERROR、看板打不开（左总"卡在出不来"）。
        #   SQLite WAL 下**读并发安全**（写仍串行，多连接不增加写冲突）。
        kwargs: dict = dict(echo=False, pool_size=10, max_overflow=20)
        if _is_sqlite(settings.DATABASE_URL):
            kwargs["connect_args"] = {
                "check_same_thread": False,
                "timeout": 120,      # SQLite 写锁内部等待120秒
            }
            # WAL模式：读写并发，小连接池减少锁竞争
        else:
            kwargs["pool_size"] = 10
            kwargs["max_overflow"] = 20
            kwargs["pool_pre_ping"] = True
        _engine = create_async_engine(settings.DATABASE_URL, **kwargs)

        # SQLite WAL 模式激活 — 每次检出连接时确保 PRAGMA 生效
        if _is_sqlite(settings.DATABASE_URL):
            @event.listens_for(_engine.sync_engine, "checkout")
            def _set_pragma(dbapi_connection, connection_record, proxy):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA busy_timeout=120000")  # 120秒忙等
                cursor.execute("PRAGMA cache_size=-8000")      # 8MB缓存
                cursor.close()

    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """获取会话工厂。"""
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _sessionmaker


async def get_session() -> AsyncSession:  # type: ignore
    """获取一个新的数据库会话（用于 FastAPI 依赖注入）。"""
    async with get_sessionmaker()() as session:
        yield session


async def close_engine() -> None:
    """关闭数据库引擎，释放连接池。"""
    global _engine, _sessionmaker, _write_lock
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _sessionmaker = None
        _write_lock = None
