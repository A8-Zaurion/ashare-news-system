"""
经济观察网抓取器 — 财经深度 / 独家调查。

v2.10.47 新增（左总 2026-10-14："还有没有其他更多的数据源？"）：
  · 市场化财经媒体（与 nbd/caixin/j21 同类，"深度调查+宏观/产业"见长）。
  · 入口：首页 https://www.eeo.com.cn/ —— 文章链接形如
      <a href="http://www.eeo.com.cn/2026/1014/1064556.shtml" target="_blank">标题</a>
    → **URL 自带日期** `/YYYY/MMDD/NNNN.shtml`（无时刻 → 当前时刻兜底）。
    ⚠️ 注意是 `/2026/1014/`（年月日连写 4 位），不是 `/2026/10/14/`。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.eeo.com.cn/"
# 形如 <a href="http://www.eeo.com.cn/2026/1014/1064556.shtml" target="_blank">标题</a>
_ITEM_RE = re.compile(
    r'<a\s[^>]*href="(https?://[a-z0-9.]*eeo\.com\.cn/\d{4}/\d{4}/\d+\.shtml)"[^>]*>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class EeoScraper(BaseScraper):
    """经济观察网 — 财经深度 / 独家调查。"""

    source_id = "eeo"
    source_name = "经济观察网"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[eeo] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[eeo] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r'/(\d{4})/(\d{2})(\d{2})/'])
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
                tags=["eeo"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[eeo] parse failed: {e}")
            return None
