"""
中国经济网（CE）抓取器 — 经济日报主办·权威财经门户。

v2.10.48 新增（左总 2026-10-14："还有吗"）：
  · 经济日报社主办的国家级财经门户（宏观/产业/地方经济）。
  · 入口：首页 http://www.ce.cn/ —— 条目形如
      <a href="http://city.ce.cn/fw/202610/t20261013_3256617.shtml" target="_blank">标题</a>
    → **URL 自带日期** `tYYYYMMDD_NNN.shtml`（子域 city/finance/... 均覆盖；无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://www.ce.cn/"
_ITEM_RE = re.compile(
    r'<a\s[^>]*href="(https?://[a-z0-9.]*ce\.cn/[^"]*?t\d{8}_\d+\.shtml)"[^>]*>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class CeScraper(BaseScraper):
    """中国经济网 — 经济日报主办。"""

    source_id = "ce"
    source_name = "中国经济网"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[ce] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[ce] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r't(\d{4})(\d{2})(\d{2})_'])
            published_at = make_dt(*d) if d else datetime.now(BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["ce"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[ce] parse failed: {e}")
            return None
