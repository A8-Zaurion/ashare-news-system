"""
国家外汇管理局（SAFE）抓取器 — 外汇储备 / 跨境资金 / 汇率 / QFII 的一手发布。

v2.10.46 新增（左总 2026-10-14："继续看还有没有其他的消息源"）：
  · 部委延伸（"一行一局一会"之外，与 A股外资/汇率/北向资金强相关）：
    "外汇储备规模""银行结售汇""跨境资金流动""QFII/RQFII 额度"等，均为月度/事件驱动首发。
  · 入口：首页 https://www.safe.gov.cn/ —— 条目形如
      <a href="/safe/2026/1006/27959.html" title="国家外汇管理局公布2026年9月末外汇储备规模数据">
    → **URL 自带日期** `/safe/YYYY/MMDD/NNNN.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.safe.gov.cn/"
# 形如 <a href="/safe/2026/1006/27959.html" title="标题" target="_blank">标题</a>
_ITEM_RE = re.compile(r'<a\s([^>]*href="(/safe/\d{4}/\d{4}/\d+\.html)"[^>]*)>(.*?)</a>', re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class SafeScraper(BaseScraper):
    """国家外汇管理局 — 外汇储备 / 跨境资金 / 汇率。"""

    source_id = "safe"
    source_name = "国家外汇管理局"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800   # 发布不密集（月度/事件）
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[safe] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[safe] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = href if href.startswith("http") else _HOME.rstrip("/") + href
            d = date_from_href(href, [r'/safe/(\d{4})/(\d{2})(\d{2})/'])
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
                tags=["safe"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[safe] parse failed: {e}")
            return None
