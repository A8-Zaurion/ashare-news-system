"""
隆众资讯（oilchem）抓取器 — 化工/能源/橡塑价格资讯。

v2.10.45 新增（左总 2026-10-14："还有没有可以加进来的消息源"）：
  · **化工板块的行业垂直第一落点**——实测首页含
    "[隆众聚焦]：成本涨 需求弱 磷酸一铵的'两难'何时能解?"
    "[隆众聚焦]：原料走势区域分化 蒽油市场支撑强弱不一"等价格分析，
    对应化工/磷化工/煤化工/化纤等一批板块。
  · 入口 https://www.oilchem.net/ ，条目 URL 形如
      https://www.oilchem.net/26-1014-16-b0e89357…html
    → URL 段 `26`(YY) + `1014`(MMDD) + `16`(HH) **自带日期 + 小时**。
  · ⚠️ 只抓首屏（不做深翻页）。
"""

import re
from typing import Any
from urllib.parse import urljoin

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.oilchem.net/"
_URL_PAT = r'(https://www\.oilchem\.net/(\d{2})-(\d{4})-(\d{1,2})-[0-9a-f]+\.html)'
# 条目 a 标签里 title 与 href 的先后顺序不定 → 两种各写一条
_RE_TITLE_FIRST = re.compile(rf'<a\b[^>]*?title="([^"]+)"[^>]*?href="{_URL_PAT}"')
_RE_HREF_FIRST = re.compile(rf'<a\b[^>]*?href="{_URL_PAT}"[^>]*?title="([^"]+)"')


class OilchemScraper(BaseScraper):
    """隆众资讯首页。"""

    source_id = "oilchem"
    source_name = "隆众资讯"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[oilchem] 首页获取失败")
            return items

        def _add(url: str, yy: str, mmdd: str, hh: str, title: str):
            url = urljoin(_HOME, url)
            if len(title) < 8 or url in seen:
                return
            seen.add(url)
            items.append({"url": url, "yy": yy, "mmdd": mmdd, "hh": hh, "title": clean_text(title)})

        for m in _RE_TITLE_FIRST.finditer(html):
            _add(m.group(2), m.group(3), m.group(4), m.group(5), m.group(1))
        for m in _RE_HREF_FIRST.finditer(html):
            _add(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5))

        logger.info(f"[oilchem] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            y = 2000 + int(raw["yy"])
            mo, d = int(raw["mmdd"][:2]), int(raw["mmdd"][2:4])
            dt = make_dt(y, mo, d, int(raw["hh"]), 0)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=raw["url"],
                title=raw["title"][:200],
                content=raw["title"][:2000],
                url=raw["url"],
                published_at=dt,
                tags=["oilchem"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[oilchem] parse failed: {e}")
            return None
