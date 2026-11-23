"""
中国电力报（CPNN）抓取器 — 电力 / 能源行业一手资讯。

v2.10.48 新增（左总 2026-10-14："还有吗"）：
  · 中电传媒主办·国家能源局主管（A股电力/新能源/电网/煤炭/储能强相关）：
    电力供需、电价政策、新能源装机、储能、电网投资。
  · 入口：首页 http://www.cpnn.com.cn/ —— 条目形如
      <a href="./news/xwtt/202610/t20261014_1919967.html" data-srcurl="">标题</a>
    → **URL 自带日期** `tYYYYMMDD_ID.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 首页含历史栏目条目 → 靠 normalize 的 24h 时间过滤自然挡住旧闻。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://www.cpnn.com.cn/"
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="((?:\./|https?://[a-z0-9.]*cpnn\.com\.cn/)[^"]*?t\d{8}_\d+\.html)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class CpnnScraper(BaseScraper):
    """中国电力报 — 电力 / 能源。"""

    source_id = "cpnn"
    source_name = "中国电力报"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[cpnn] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[cpnn] 抓取完成: fetched={len(items)}")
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
                tags=["cpnn"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[cpnn] parse failed: {e}")
            return None
