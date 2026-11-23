"""
商务部新闻发布抓取器 — 外贸 / 消费 / 对外经贸。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **官方原发源**：外贸数据、消费政策、对外经贸磋商的一手发布。
  · 入口：新闻发布 http://www.mofcom.gov.cn/xwfb/
  · 条目形如
      <li><a href="/xwfb/ldrhd/art/2026/art_xxx.html" title="标题">标题</a><span>[2026-10-14]</span></li>
    → 日期取自尾部 <span>[YYYY-MM-DD]</span>。
  · ⚠️ 首页含"领导人活动/司局负责人发布/例行发布会"等多栏目，统一按 <li> 结构抓取。
  · ⚠️ 只抓首屏（一轮一次请求），降低风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.mofcom.gov.cn"
_HOME = f"{_ORIGIN}/xwfb/"
# <li> <a href="/xwfb/..." title="标题" ...>标题</a><span>[2026-10-14]</span> </li>
_ITEM_RE = re.compile(
    r'<li>\s*<a href="(/xwfb/[^"]+)"[^>]*title="([^"]*)"[^>]*>[^<]*</a>\s*'
    r'<span>\[(\d{4})-(\d{2})-(\d{2})\]</span>', re.S)


class MofcomScraper(BaseScraper):
    """商务部新闻发布 — 外贸 / 消费 / 对外经贸。"""

    source_id = "mofcom"
    source_name = "商务部"
    poll_interval_trading = 0
    poll_interval_after_hours = 900
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mofcom] 新闻发布页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, title = m.group(1), m.group(2).strip()
            ymd = (m.group(3), m.group(4), m.group(5))
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title, "ymd": ymd})
        logger.info(f"[mofcom] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            href, title, ymd = raw["href"], raw["title"], raw["ymd"]
            published_at = make_dt(int(ymd[0]), int(ymd[1]), int(ymd[2])) \
                or datetime.now(BEIJING_TZ)
            url = href if href.startswith("http") else _ORIGIN + href
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["mofcom"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[mofcom] parse failed: {e}")
            return None
