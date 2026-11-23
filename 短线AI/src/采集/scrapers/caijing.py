"""
财经网（CAIJING）抓取器 — 《财经》杂志旗下财经媒体。

v2.10.48 新增（左总 2026-10-14："还有吗"）：
  · 财经网（finance/tech/stock 子域），宏观/金融/产业/公司。
  · 入口：首页 https://www.caijing.com.cn/ —— 条目形如
      <a href="http://finance.caijing.com.cn/20261014/5187824.shtml" target="_blank">标题</a>
    → **URL 自带日期** `/YYYYMMDD/NNN.shtml`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.caijing.com.cn/"
_ITEM_RE = re.compile(
    r'<a\s[^>]*href="(https?://[a-z0-9.]*\.caijing\.com\.cn/\d{8}/\d+\.shtml)"[^>]*>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class CaijingScraper(BaseScraper):
    """财经网 — 《财经》杂志旗下。"""

    source_id = "caijing"
    source_name = "财经网"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[caijing] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[caijing] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r'/(\d{4})(\d{2})(\d{2})/'])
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
                tags=["caijing"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[caijing] parse failed: {e}")
            return None
