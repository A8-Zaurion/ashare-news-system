"""
国家能源局抓取器 — 新闻中心要闻（官方原发）。

v2.10.42 新增（左总 2026-10-14："争夺一手消息，增加权威性"）：
  · **官方原发源** —— 新能源 / 电力 / 煤炭 / 天然气 / 储能 等 A 股高热度题材的
    政策与供需口径源头（"部署煤炭安全稳产保供""采暖季天然气保供形势研判"等）。
  · 入口：新闻中心 https://www.nea.gov.cn/xwzx/index.htm —— 服务端渲染，条目形如
      <a href="../20260913/<hash>/c.html" target="_blank">标题</a>
    → **URL 带日期**（`../YYYYMMDD/<hash>/c.html`）。
  · ⚠️ 只抓首屏（不做深翻页）：一轮一次请求，最不容易触发风控。
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.nea.gov.cn/xwzx/index.htm"
_ITEM_RE = re.compile(
    r'<a href="(\.\./(\d{4})(\d{2})(\d{2})/[0-9a-f]+/c\.html)"[^>]*>(.*?)</a>', re.S)


class NeaScraper(BaseScraper):
    """国家能源局新闻中心要闻。"""

    source_id = "nea"
    source_name = "国家能源局"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 1800  # 官方源更新慢 → 长间隔
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[nea] 新闻中心获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, y, mo, d, raw_title = m.groups()
            title = clean_text(raw_title)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({
                "href": urljoin(_HOME, href),
                "title": title,
                "ymd": (int(y), int(mo), int(d)),
            })
        logger.info(f"[nea] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            published_at = make_dt(*raw["ymd"])
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["nea"],
                importance=0,
                raw_json={"href": href, "title": title, "ymd": list(raw["ymd"])},
            )
        except Exception as e:
            logger.error(f"[nea] parse failed: {e}")
            return None
