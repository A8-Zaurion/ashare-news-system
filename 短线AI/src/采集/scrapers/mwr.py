"""
水利部（MWR）抓取器 — 水利 / 基建 / 防汛的一手发布。

v2.10.47 新增（左总 2026-10-14："还有没有其他更多的数据源？"）：
  · 官方原发（A股水利/基建/水泥/管材/防汛抗旱强相关）：重大水利工程开工、
    水库调度、水利投资进度、防汛应急响应等，均为首发。
  · 入口：首页 http://www.mwr.gov.cn/ —— 条目形如
      <a href="./xw/sjzs/202610/t20261003_2144078.html">标题</a>
    → **URL 自带日期** `tYYYYMMDD_ID.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://www.mwr.gov.cn/"
# 相对链接（./xw/...）或本站绝对链接，URL 带 tYYYYMMDD_ID.html
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="((?:\./|https?://[a-z0-9.]*mwr\.gov\.cn/)[^"]*?t\d{8}_\d+\.html)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class MwrScraper(BaseScraper):
    """水利部 — 水利 / 基建 / 防汛。"""

    source_id = "mwr"
    source_name = "水利部"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mwr] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[mwr] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            if href.startswith("./"):
                full = _HOME.rstrip("/") + href[1:]
            elif href.startswith("/"):
                full = _HOME.rstrip("/") + href
            else:
                full = href
            d = date_from_href(href, [r't(\d{4})(\d{2})(\d{2})_'])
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
                tags=["mwr"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[mwr] parse failed: {e}")
            return None
