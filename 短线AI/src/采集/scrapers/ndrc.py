"""
国家发展改革委（发改委）新闻发布抓取器 — 产业政策 / 价格调控 / 发布会。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **官方原发源**：产业政策、成品油调价、区域战略等一手发布，媒体常滞后转载。
  · 入口：新闻动态-新闻发布 https://www.ndrc.gov.cn/xwdt/xwfb/
  · 条目形如
      <li><a href="./202610/t20261013_1408128.html" title="标题">标题</a><span>2026/10/13</span></li>
    → 日期取自 URL 的 t(YYYYMMDD)（或 <span>）。
  · ⚠️ 只抓首屏（一轮一次请求），降低风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "https://www.ndrc.gov.cn"
_HOME = f"{_ORIGIN}/xwdt/xwfb/"
# <li><a href="./202610/t20261013_1408128.html" target="_blank" title="...">
_ITEM_RE = re.compile(
    r'<li><a href="(\./\d{6}/t\d{8}_\d+\.html)"[^>]*title="([^"]*)"')


class NdrcScraper(BaseScraper):
    """发改委新闻发布 — 产业政策 / 价格调控。"""

    source_id = "ndrc"
    source_name = "发改委"
    poll_interval_trading = 0
    poll_interval_after_hours = 900
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[ndrc] 新闻发布页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, title = m.group(1), m.group(2).strip()
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[ndrc] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            href, title = raw["href"], raw["title"]
            # 相对路径 "./202610/t20261013_1408128.html" → 去掉前导 "./"
            rel = href[2:] if href.startswith("./") else href.lstrip("/")
            url = f"{_ORIGIN}/xwdt/xwfb/{rel}"
            d = date_from_href(href, [r't(\d{4})(\d{2})(\d{2})_'])
            published_at = make_dt(*d) if d else datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["ndrc"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[ndrc] parse failed: {e}")
            return None
