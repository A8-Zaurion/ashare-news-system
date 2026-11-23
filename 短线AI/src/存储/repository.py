"""
Repository 模式 — 封装数据库 CRUD 操作。
"""

from datetime import datetime, timedelta, timezone
from typing import Sequence
from uuid import UUID

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from src.存储.models import (
    NewsItem,
    NewsCrossRef,
    ModerateAnalysis,
    DeepAnalysis,
    ScrapingLog,
)


# ═══════════════════════════════════════════════════════════════
# NewsItem
# ═══════════════════════════════════════════════════════════════

async def upsert_news(session: AsyncSession, item: NewsItem) -> NewsItem:
    """插入新闻。如果 source_id + source_item_id 已存在则忽略。

    Returns:
        已插入的 NewsItem（如果已存在则返回现有的）。
    """
    existing = await session.scalar(
        select(NewsItem).where(
            NewsItem.source_id == item.source_id,
            NewsItem.source_item_id == item.source_item_id,
        )
    )
    if existing is not None:
        return existing

    session.add(item)
    await session.flush()
    return item


async def get_news_by_id(session: AsyncSession, news_id: UUID) -> NewsItem | None:
    # 🔴 v2.10.106（2026-10-20）：`id` 列是 `String(36)`，直接把 UUID 对象丢给 SQLite 会抛
    #   `Error binding parameter 1: type 'UUID' is not supported` ⇒ `/api/v1/news/{id}` **一直 500**
    #   （此前没有调用方，所以没人发现；消息看板"点开 AI 分析要正文"会用到它）。
    return await session.get(NewsItem, str(news_id))


async def list_news_by_ids(
    session: AsyncSession,
    ids: Sequence[str],
) -> Sequence[NewsItem]:
    """按主键 ID 批量查询（v2.7.36 消息看板只读 AI 初筛结果用）。

    保持 published_at 倒序（与 list_news 一致），过滤不存在的 ID。
    """
    if not ids:
        return []
    stmt = (
        select(NewsItem)
        .where(NewsItem.id.in_(ids))
        .order_by(NewsItem.published_at.desc())
    )
    result = await session.execute(stmt)
    return result.scalars().all()


async def list_news(
    session: AsyncSession,
    source_id: str | None = None,
    min_importance: int = 0,
    after: datetime | None = None,
    before: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[NewsItem]:
    """分页查询新闻列表。"""
    stmt = select(NewsItem).order_by(NewsItem.published_at.desc())

    if source_id:
        stmt = stmt.where(NewsItem.source_id == source_id)
    if min_importance > 0:
        stmt = stmt.where(NewsItem.importance >= min_importance)
    if after:
        stmt = stmt.where(NewsItem.published_at >= after)
    if before:
        stmt = stmt.where(NewsItem.published_at <= before)

    result = await session.execute(stmt.offset(offset).limit(limit))
    return result.scalars().all()


async def search_news(
    session: AsyncSession,
    query: str,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[NewsItem]:
    """全文搜索（简单 ILIKE 匹配）。"""
    pattern = f"%{query}%"
    stmt = (
        select(NewsItem)
        .where(
            (NewsItem.title.ilike(pattern)) |
            (NewsItem.content.ilike(pattern))
        )
        .order_by(NewsItem.published_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return result.scalars().all()


async def get_recent_simhashes(
    session: AsyncSession,
    window_minutes: int = 60,
) -> list[tuple[str, int]]:
    """获取时间窗口内的 (news_id, simhash) 列表，用于去重比较。"""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
    stmt = select(NewsItem.id, NewsItem.simhash).where(
        and_(
            NewsItem.ingested_at >= cutoff,
            NewsItem.simhash.isnot(None),
        )
    )
    result = await session.execute(stmt)
    items = []
    for row in result.all():
        if row[1] is not None:
            simhash_str = str(row[1])
            try:
                items.append((row[0], int(simhash_str)))
            except ValueError:
                pass
    return items


async def get_hot_news(
    session: AsyncSession,
    hours: int = 24,
    limit: int = 20,
) -> Sequence[NewsItem]:
    """获取最近N小时内的高热度新闻。"""
    # v2.7.90：published_at 为北京时间(naive)，窗口须按北京时间算（原 UTC 写法多放宽 8 小时）
    cutoff = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None) - timedelta(hours=hours)
    stmt = (
        select(NewsItem)
        .where(NewsItem.published_at >= cutoff)
        .order_by(NewsItem.importance.desc(), NewsItem.published_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return result.scalars().all()


async def count_news(
    session: AsyncSession,
    source_id: str | None = None,
    after: datetime | None = None,
) -> int:
    """统计新闻总数。"""
    stmt = select(func.count(NewsItem.id))
    if source_id:
        stmt = stmt.where(NewsItem.source_id == source_id)
    if after:
        stmt = stmt.where(NewsItem.published_at >= after)
    result = await session.execute(stmt)
    return result.scalar() or 0


# ═══════════════════════════════════════════════════════════════
# NewsCrossRef
# ═══════════════════════════════════════════════════════════════

async def add_cross_ref(
    session: AsyncSession,
    primary_id: UUID,
    duplicate_id: UUID,
    similarity: float = 0.0,
    method: str = "simhash",
) -> NewsCrossRef:
    """添加去重关系。"""
    ref = NewsCrossRef(
        primary_news_id=primary_id,
        duplicate_news_id=duplicate_id,
        similarity_score=similarity,
        method=method,
    )
    session.add(ref)
    await session.flush()
    return ref


# ═══════════════════════════════════════════════════════════════
# ModerateAnalysis
# ═══════════════════════════════════════════════════════════════

async def upsert_moderate_analysis(
    session: AsyncSession,
    analysis: ModerateAnalysis,
) -> ModerateAnalysis:
    """插入或更新中度分析结果。"""
    existing = await session.scalar(
        select(ModerateAnalysis).where(ModerateAnalysis.news_id == analysis.news_id)
    )
    if existing:
        existing.key_points = analysis.key_points
        existing.related_stocks = analysis.related_stocks
        existing.related_sectors = analysis.related_sectors
        existing.sentiment = analysis.sentiment
        existing.summary = analysis.summary
        existing.model_used = analysis.model_used
        existing.processing_ms = analysis.processing_ms
        existing.analyzed_at = analysis.analyzed_at
    else:
        session.add(analysis)
    await session.flush()
    return existing or analysis


async def get_moderate_analysis(
    session: AsyncSession, news_id: UUID
) -> ModerateAnalysis | None:
    """通过 news_id (外键) 查找分析结果。"""
    result = await session.execute(
        select(ModerateAnalysis).where(ModerateAnalysis.news_id == str(news_id))
    )
    return result.scalar_one_or_none()


# ═══════════════════════════════════════════════════════════════
# DeepAnalysis
# ═══════════════════════════════════════════════════════════════

async def upsert_deep_analysis(
    session: AsyncSession,
    analysis: DeepAnalysis,
) -> DeepAnalysis:
    """插入或更新深度分析结果。"""
    existing = await session.scalar(
        select(DeepAnalysis).where(DeepAnalysis.news_id == analysis.news_id)
    )
    if existing:
        existing.market_impact = analysis.market_impact
        existing.sector_chain = analysis.sector_chain
        existing.risk_assessment = analysis.risk_assessment
        existing.historical_context = analysis.historical_context
        existing.trading_suggestion = analysis.trading_suggestion
        existing.related_news_ids = analysis.related_news_ids
        existing.model_used = analysis.model_used
        existing.processing_ms = analysis.processing_ms
        existing.analyzed_at = analysis.analyzed_at
    else:
        session.add(analysis)
    await session.flush()
    return existing or analysis


async def get_deep_analysis(
    session: AsyncSession, news_id: UUID
) -> DeepAnalysis | None:
    """通过 news_id (外键) 查找深度分析结果。"""
    result = await session.execute(
        select(DeepAnalysis).where(DeepAnalysis.news_id == str(news_id))
    )
    return result.scalar_one_or_none()


# ═══════════════════════════════════════════════════════════════
# ScrapingLog
# ═══════════════════════════════════════════════════════════════

async def create_scraping_log(
    session: AsyncSession,
    source_id: str,
    started_at: datetime,
) -> ScrapingLog:
    """创建抓取日志（开始抓取时调用）。"""
    log = ScrapingLog(
        source_id=source_id,
        started_at=started_at,
        status="running",
    )
    session.add(log)
    await session.flush()
    return log


async def update_scraping_log(
    session: AsyncSession,
    log_id: UUID,
    *,
    items_fetched: int | None = None,
    items_new: int | None = None,
    items_duplicate: int | None = None,
    error_message: str | None = None,
    status: str = "success",
) -> None:
    """更新抓取日志（抓取完成时调用）。"""
    log = await session.get(ScrapingLog, log_id)
    if log is None:
        return
    log.ended_at = datetime.now(timezone.utc)
    log.status = status
    if items_fetched is not None:
        log.items_fetched = items_fetched
    if items_new is not None:
        log.items_new = items_new
    if items_duplicate is not None:
        log.items_duplicate = items_duplicate
    if error_message is not None:
        log.error_message = error_message
    await session.flush()
