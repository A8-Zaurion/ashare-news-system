"""
生态环境部（MEE）抓取器 — 环保 / 双碳 / 污染防治的一手发布。

v2.10.46 新增（左总 2026-10-14："继续看还有没有其他的消息源"）：
  · 部委延伸（A股环保/双碳/新能源/钢铁水泥限产强相关）：例行新闻发布会、
    空气质量与排放数据、固废/新污染物治理行动、碳市场等。
  · 入口：首页 https://www.mee.gov.cn/ —— 条目形如
      <a href="./ywdt/xwfb/202609/t20260930_1175612.shtml" target="_blank">标题</a>
    → **URL 自带日期** `tYYYYMMDD_ID.shtml`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.mee.gov.cn/"
# 形如 <a href="./ywdt/xwfb/202609/t20260930_1175612.shtml" target="_blank">标题</a>
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="(\./(?:ywdt|xwdt)/[a-z]+/\d{6}/t\d{8}_\d+\.shtml)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class MeeScraper(BaseScraper):
    """生态环境部 — 环保 / 双碳 / 污染防治。"""

    source_id = "mee"
    source_name = "生态环境部"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mee] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[mee] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = _HOME.rstrip("/") + href[1:] if href.startswith(".") else href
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
                tags=["mee"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[mee] parse failed: {e}")
            return None
