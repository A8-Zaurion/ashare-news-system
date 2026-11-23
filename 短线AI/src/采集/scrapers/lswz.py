"""
国家粮食和物资储备局（LSWZ）抓取器 — 粮食 / 物资储备的一手发布。

v2.10.47 新增（左总 2026-10-14："还有没有其他更多的数据源？"）：
  · 官方原发（与 moa 农业农村部互补：moa 管种植/价格，lswz 管**收购/储备/轮换/抛储**）。
    A股相关：粮食安全、种业、粮油加工、储备棉/糖/肉。
  · 入口：首页 https://www.lswz.gov.cn/ —— 条目形如
      <a href="https://www.lswz.gov.cn/html/xinwen/2026-09/29/content_295476.shtml"
         target="_blank" title='标题'  >标题</a>
    → **URL 自带日期** `/html/xinwen/YYYY-MM/DD/content_NNNNN.shtml`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）；标题优先取 `title=` 属性，缺失时取 <a> 内容。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.lswz.gov.cn/"
# 形如 <a href="https://www.lswz.gov.cn/html/xinwen/2026-09/29/content_295476.shtml" title='标题' ...>
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="(https?://[a-z0-9.]*lswz\.gov\.cn/html/[a-z]+/\d{4}-\d{2}/\d{2}/content_\d+\.shtml)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class LswzScraper(BaseScraper):
    """国家粮食和物资储备局 — 粮食 / 物资储备。"""

    source_id = "lswz"
    source_name = "国家粮食和物资储备局"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[lswz] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[lswz] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r'/(\d{4})-(\d{2})/(\d{2})/'])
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
                tags=["lswz"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[lswz] parse failed: {e}")
            return None
