"""
两阶段去重 + 交叉验证引擎。

阶段一: source_id + source_item_id 精确匹配
阶段二: SimHash 跨源去重 + 交叉验证标记
"""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.工具.hash import compute_simhash, is_similar
from src.工具.text import tokenize_cached
from src.存储 import repository as repo
from src.存储.models import NewsItem as NewsItemModel
from src.采集.scrapers.base import NewsItem
from src.配置.settings import settings


async def deduplicate(
    session: AsyncSession,
    item: NewsItem,
) -> tuple[str | None, bool, str | None]:
    """去重并交叉验证。

    Returns:
        (news_id, is_new, confirmed_by_source)
        - is_new=True: 新消息
        - is_new=False: 重复
        - confirmed_by_source: 如果是新消息但被其他源确认，返回已存在的源ID
          (用于显示"✅ 已由XX源确认")
    """
    # ── 阶段一: 精确去重 ──
    result = await session.execute(
        select(NewsItemModel).where(
            NewsItemModel.source_id == item.source_id,
            NewsItemModel.source_item_id == item.source_item_id,
        )
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        return (str(existing.id), False, None)

    # ── 计算 SimHash ──
    text = item.title + " " + (item.content[:300] if item.content else "")
    tokens = list(tokenize_cached(text))
    fingerprint = compute_simhash(tokens)
    item.simhash = fingerprint

    # ── 跨源交叉验证 ──
    confirmed_by = None
    recent = await repo.get_recent_simhashes(
        session,
        window_minutes=settings.DEDUP_SIMILARITY_WINDOW_MINUTES,
    )

    primary_id = None
    for existing_id, existing_fp in recent:
        if is_similar(fingerprint, existing_fp, threshold=settings.DEDUP_HAMMING_DISTANCE):
            # 找到了其他源报道的同一事件
            primary_id = existing_id
            # 查出是哪个源先报的
            ref_result = await session.execute(
                select(NewsItemModel.source_id).where(NewsItemModel.id == existing_id)
            )
            ref_source = ref_result.scalar_one_or_none()
            if ref_source and ref_source != item.source_id:
                confirmed_by = ref_source
            break

    # ── 存入数据库 ──
    db_item = NewsItemModel(
        source_id=item.source_id,
        source_item_id=item.source_item_id,
        title=item.title,
        content=item.content,
        url=item.url,
        published_at=item.published_at,
        simhash=str(fingerprint),
        tags=item.tags,
        importance=item.importance,
        raw_json=item.raw_json,
    )
    session.add(db_item)
    await session.flush()

    # 如果是被确认的重复消息，创建交叉引用
    if primary_id:
        await repo.add_cross_ref(
            session,
            primary_id=primary_id,
            duplicate_id=db_item.id,
            similarity=1.0 - (fingerprint ^ existing_fp).bit_count() / 64.0,
            method="simhash",
        )
        # 返回 primary_id 避免产生重复推送
        return (str(primary_id), False, confirmed_by)

    return (str(db_item.id), True, None)


async def is_stale_news(
    session: AsyncSession,
    item: NewsItem,
    hours: int = 72,
) -> bool:
    """检查是否为旧闻重发：在最近N小时内是否存在SimHash相似的消息。
    如果存在，说明这条消息的利好早已出尽，不应再推。

    Args:
        session: 数据库会话
        item: 待检查的消息（必须已有simhash）
        hours: 历史窗口（默认72小时）

    Returns:
        True = 旧闻重发，应降级或跳过
    """
    if not item.simhash:
        return False

    fingerprint = int(item.simhash)
    old_items = await repo.get_recent_simhashes(
        session,
        window_minutes=hours * 60,
    )

    for existing_id, existing_fp in old_items:
        if is_similar(fingerprint, existing_fp, threshold=settings.DEDUP_HAMMING_DISTANCE):
            # 检查这条旧消息是多久前的
            from sqlalchemy import select
            ref = await session.execute(
                select(NewsItemModel.published_at).where(NewsItemModel.id == existing_id)
            )
            ref_time = ref.scalar_one_or_none()
            if ref_time:
                from datetime import datetime, timezone, timedelta
                now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
                if ref_time.tzinfo is not None:
                    ref_time = ref_time.replace(tzinfo=None)
                age_hours = (now_utc - ref_time).total_seconds() / 3600
                if age_hours > 2:  # 超过2小时=旧闻，利好早已出尽
                    return True
            # 不break，继续检查其他匹配（可能有一个更早的）

    return False
