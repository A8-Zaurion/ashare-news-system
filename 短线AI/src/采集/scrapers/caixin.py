"""
财新网抓取器 — 财经深度 / 独家调查（首页多频道文章流）。

v2.10.46 新增（左总 2026-10-14："继续看还有没有其他的消息源"）：
  · 市场化财经头部，**独家调查多**（社融/信贷、A股资金、部委人事、产业深度）。
  · 入口：首页 https://www.caixin.com/ —— 文章链接形如
      <a href="https://finance.caixin.com/2026-10-14/102493447.html">A股缩量走低 谁在减仓？</a>
    → 子域名覆盖 finance/companies/economy/opinion/china/international/science，
      **URL 直接带日期** `/YYYY-MM-DD/NNNN.html`（无时刻 → 当前时刻兜底）。
  · ⚠️ 财新**正文有付费墙**，但**列表页标题免费可读** —— 本采集器只用标题（与其它源口径一致）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.caixin.com/"
# 形如 <a href="https://finance.caixin.com/2026-10-14/102493447.html">标题</a>
_ITEM_RE = re.compile(
    r'<a\s[^>]*href="(https://[a-z0-9]+\.caixin\.com/\d{4}-\d{2}-\d{2}/\d+\.html)"[^>]*>(.*?)</a>',
    re.S)


class CaixinScraper(BaseScraper):
    """财新网 — 财经深度 / 独家调查。"""

    source_id = "caixin"
    source_name = "财新网"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[caixin] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[caixin] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            d = date_from_href(href, [r'/(\d{4})-(\d{2})-(\d{2})/'])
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
                tags=["caixin"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[caixin] parse failed: {e}")
            return None
