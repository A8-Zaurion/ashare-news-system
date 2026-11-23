"""
国家知识产权局（CNIPA）抓取器 — 专利/商标/知识产权政策一手发布。

v2.10.48 新增（左总 2026-10-14："还有吗"）：
  · 官方原发（A股相关：创新药专利、半导体/芯片专利、知识产权保护政策、
    专利密集型产业统计）。
  · 入口：首页 https://www.cnipa.gov.cn/ —— 条目形如
      <a target="_blank" title="标题" href="/art/2026/9/30/art_53_208393.html">标题</a>
    → **URL 自带日期** `/art/YYYY/M/D/art_XX_NNNNNN.html`（月/日不补零；无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）；标题优先取 `title=` 属性。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.cnipa.gov.cn"
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="(/art/\d{4}/\d{1,2}/\d{1,2}/art_\d+_\d+\.html)"[^>]*)>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class CnipaScraper(BaseScraper):
    """国家知识产权局 — 专利/商标/知识产权政策。"""

    source_id = "cnipa"
    source_name = "国家知识产权局"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME + "/", timeout=self.timeout)
        if not html:
            logger.warning("[cnipa] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[cnipa] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = href if href.startswith("http") else _HOME + href
            d = date_from_href(href, [r'/art/(\d{4})/(\d{1,2})/(\d{1,2})/'])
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
                tags=["cnipa"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[cnipa] parse failed: {e}")
            return None
