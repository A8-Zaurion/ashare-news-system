"""
交通运输部（MOT）抓取器 — 交通/物流/港口/基建的一手发布。

v2.10.46 新增（左总 2026-10-14："继续看还有没有其他的消息源"）：
  · 部委延伸（A股交运/港口/物流/基建/铁路强相关）：港口吞吐、公路/铁路投资、
    物流景气、运输统计、重大工程等。
  · 入口：首页 https://www.mot.gov.cn/ —— 条目形如
      <a href="./xinwen/jiaotongyaowen/202610/t20261014_4225849.html" target="_blank">
      <a href="./xinwen/tupianxinwen/202610/t20261014_4225855.html" title="标题">
    → **URL 自带日期** `tYYYYMMDD_ID.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）；标题优先取 `title=` 属性，缺失时取 <a> 内容。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.mot.gov.cn/"
# 相对链接（./xinwen/...）或本站其它域名（xxgk.mot.gov.cn/...），URL 带 tYYYYMMDD_ID.html
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="((?:\./|https?://[a-z0-9.]*mot\.gov\.cn/)[^"]*?t\d{8}_\d+\.html)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class MotScraper(BaseScraper):
    """交通运输部 — 交通 / 物流 / 港口 / 基建。"""

    source_id = "mot"
    source_name = "交通运输部"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mot] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[mot] 抓取完成: fetched={len(items)}")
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
                tags=["mot"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[mot] parse failed: {e}")
            return None
