"""
消息归一化器 — 确保所有字段符合 NewsItem 规范 + 时间过滤。
"""

from datetime import datetime, timezone

from src.采集.scrapers.base import NewsItem
from src.工具.shared import BEIJING_TZ, is_trading_time


def normalize(item: NewsItem, allow_older: bool = False,
              max_age: int | None = None) -> NewsItem | None:
    """归一化 NewsItem + 时间过滤。

    - 盘中：只收今天的消息
    - 盘前/盘后：只收24小时内的消息
    - allow_older=True（开机追补）：收48小时内的消息（覆盖周末停盘期）
    - max_age=<秒>：**显式覆盖时间上限**（v2.9.57，供「历史消息回填」用）
    - 旧消息返回 None（被过滤掉）

    ⚠️ `max_age` 不传（None）时，行为与旧版**完全一致**（三种模式照旧）。
       只有回填脚本会传它 —— 否则历史消息会被那 48 小时上限全部丢掉
       （2026-10-03 实测：见闻挖回 14 天，只入库 6 条，就是这个原因）。
    """
    if not item.title:
        item.title = item.content[:100] if item.content else "(无标题)"

    # v2.9.13：兜底与 naive 值一律按【北京时间】处理。
    # 库里 published_at 存的是北京时间(naive)，原实现用 UTC 有两个坑：
    #   ① 兜底 datetime.now(timezone.utc) → 写入的记录比真实北京时间少 8 小时
    #      （历史上 eastmoney/tencent 那 2536/5791 条全落在凌晨，就是这么来的；
    #        另：cninfo 是源本身只给日期、时间恒为 00:00，属另一回事）
    #   ② naive 值 .replace(tzinfo=utc) → age 少算 8 小时 → 时间过滤偏宽松、
    #      多收 8 小时前的旧消息
    if item.published_at is None:
        item.published_at = datetime.now(BEIJING_TZ)

    # 时间过滤（统一按 aware 北京时间比较）
    now = datetime.now(BEIJING_TZ)
    if item.published_at.tzinfo is None:
        item.published_at = item.published_at.replace(tzinfo=BEIJING_TZ)
    age = (now - item.published_at).total_seconds()

    # 今天北京时间 00:00 对应 UTC 时间
    today_start_bj = datetime.now(BEIJING_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    today_start_utc = today_start_bj.astimezone(timezone.utc)
    age_since_today_start = (now - today_start_utc).total_seconds()

    if max_age is not None:
        pass  # v2.9.57：回填模式 —— 用调用方给的时限，不再按盘中/盘后/追补三档
    elif allow_older:
        max_age = 172800  # 开机追补：48小时（覆盖周五收盘→周一开盘）
    elif is_trading_time():
        max_age = max(600, age_since_today_start)  # 盘中：当天消息全收，至少10分钟窗口
    else:
        max_age = 86400  # 盘后：24小时

    if age > max_age:
        return None

    # 防止过长内容
    if len(item.content) > 50000:
        item.content = item.content[:50000]

    return item
