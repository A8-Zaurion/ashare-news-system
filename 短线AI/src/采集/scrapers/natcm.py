"""国家中医药管理局（natcm）抓取器 — 中医药政策一手发布。v2.10.49 加源。

入口 http://www.natcm.gov.cn/ —— 条目 <a href="/xinxifabu/shizhengyaowen/2026-10-14/38874.html">
→ URL 自带日期 /栏目/YYYY-MM-DD/NNN.html（无时刻 → 当前时刻兜底）。只抓首屏。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://www.natcm.gov.cn"
_ITEM_RE = re.compile(r'<a\s([^>]*href="(/[a-z]+/[a-z]+/\d{4}-\d{2}-\d{2}/\d+\.html)"[^>]*)>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class NatcmScraper(BaseScraper):
    source_id = "natcm"
    source_name = "国家中医药管理局"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME + "/", timeout=self.timeout)
        if not html:
            logger.warning("[natcm] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[natcm] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = href if href.startswith("http") else _HOME + href
            d = date_from_href(href, [r'/(\d{4})-(\d{2})-(\d{2})/'])
            published_at = make_dt(*d) if d else datetime.now(BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(source_id=self.source_id, source_item_id=full, title=title[:200],
                            content=title[:2000], url=full, published_at=published_at,
                            tags=["natcm"], importance=0, raw_json=raw)
        except Exception as e:
            logger.error(f"[natcm] parse failed: {e}")
            return None
