"""
经济参考报（JJckb）抓取器 — 新华社主办·权威财经。

v2.10.48 新增（左总 2026-10-14："还有吗"）：
  · 新华社旗下权威财经日报（宏观/政策/产业/公司）。
  · 入口：首页 http://jjckb.xinhuanet.com/ —— 条目形如
      <a href="20261013/9342b6e501ce40fb862c60f445534b64/c.html" target="_blank">标题</a>
    → **URL 自带日期** `YYYYMMDD/<hash>/c.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://jjckb.xinhuanet.com/"
_ITEM_RE = re.compile(r'<a\s[^>]*href="(\d{8}/[0-9a-f]{16,}/c\.html)"[^>]*>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class JjckbScraper(BaseScraper):
    """经济参考报 — 新华社权威财经。"""

    source_id = "jjckb"
    source_name = "经济参考报"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[jjckb] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[jjckb] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = href if href.startswith("http") else _HOME + href
            d = date_from_href(href, [r'^(\d{4})(\d{2})(\d{2})/'])
            published_at = make_dt(*d) if d else datetime.now(BEIJING_TZ)
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=full,
                title=title[:200],
                content=title[:2000],
                url=full,
                published_at=published_at,
                tags=["jjckb"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[jjckb] parse failed: {e}")
            return None
