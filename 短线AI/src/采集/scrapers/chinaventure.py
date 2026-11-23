"""投中网（chinaventure）抓取器 — 创投/一级市场/PE-VC 资讯。v2.10.50 加源。

入口 https://www.chinaventure.com.cn/ —— 条目 <a href="https://www.chinaventure.com.cn/news/78-20261012-393582.html">
→ URL 带日期 /news/栏目-YYYYMMDD-ID.html（无时刻 → 当前时刻兜底）。只抓首屏。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.chinaventure.com.cn/"
_ITEM_RE = re.compile(
    r'<a\s[^>]*href="(https?://[a-z0-9.]*chinaventure\.com\.cn/news/\d+-\d{8}-\d+\.html)"[^>]*>(.*?)</a>', re.S)


class ChinaventureScraper(BaseScraper):
    source_id = "chinaventure"
    source_name = "投中网"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[chinaventure] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[chinaventure] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r'-(\d{4})(\d{2})(\d{2})-'])
            published_at = make_dt(*d) if d else datetime.now(BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(source_id=self.source_id, source_item_id=href, title=title[:200],
                            content=title[:2000], url=href, published_at=published_at,
                            tags=["chinaventure"], importance=0, raw_json=raw)
        except Exception as e:
            logger.error(f"[chinaventure] parse failed: {e}")
            return None
