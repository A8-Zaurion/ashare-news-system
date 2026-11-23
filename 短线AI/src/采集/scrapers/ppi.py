"""
生意社（100ppi）抓取器 — 大宗商品价格动态（化工/有色/能源/农副）。

v2.10.45 新增（左总 2026-10-14："还有没有可以加进来的消息源"）：
  · **大宗商品涨跌的第一落点**——实测含"生意社六氟磷酸锂10月14日均…"
    "生意社镓10月14日均线上穿""生意社棕榈油(期)…"等，对应锂电/有色/化工等板块。
  · 入口 https://www.100ppi.com/news/ ，条目形如
      <li><span class="fr">10-14</span> … <a href="detail-20261014-6345384.html" title="标题">
    → URL 段 `20261014` **自带完整日期**（无精确时刻，缺时用抓取时刻兜底）。
  · ⚠️ 只抓首屏（不做深翻页）。
"""

import re
from typing import Any
from urllib.parse import urljoin

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.100ppi.com/news/"
_ITEM_RE = re.compile(
    r'<li>\s*<span class="fr">(\d{2}-\d{2})</span>.{0,300}?'
    r'<a\s+href="(detail-(\d{8})-\d+\.html)"[^>]*title="([^"]+)"', re.S)


class PpiScraper(BaseScraper):
    """生意社·资讯。"""

    source_id = "100ppi"
    source_name = "生意社"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[100ppi] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, ymd, title = m.group(2), m.group(3), clean_text(m.group(4))
            url = urljoin(_HOME, href)
            if len(title) < 8 or url in seen:
                continue
            seen.add(url)
            items.append({"url": url, "ymd": ymd, "title": title})
        logger.info(f"[100ppi] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            ymd = raw["ymd"]
            y, mo, d = int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8])
            dt = make_dt(y, mo, d)      # 无精确时刻 → 用抓取时刻兜底
            return NewsItem(
                source_id=self.source_id,
                source_item_id=raw["url"],
                title=raw["title"][:200],
                content=raw["title"][:2000],
                url=raw["url"],
                published_at=dt,
                tags=["100ppi"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[100ppi] parse failed: {e}")
            return None
