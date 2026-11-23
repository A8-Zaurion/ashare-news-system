"""
米内网（MENET）抓取器 — 医药行业垂直（A股医药板块的信息缺口）。

v2.10.47 新增（左总 2026-10-14："还有没有其他更多的数据源？"）：
  · 医药行业垂直站（现有源里只有「国家医保局 nhsa」管政策，缺**医药产业/药企/集采/新药**视角）。
  · 入口：首页 https://www.menet.com.cn/ —— 条目形如
      <a href="/info/202610/202610120926162616_151284.shtml" class="list9_B" target="_blank">老牌中药企业高管变动</a>
    → **URL 自带精确到秒的时间戳** `YYYYMMDDHHMMSS`（年月日时分秒 → 时间最准，无需兜底）。
  · ⚠️ 只抓首屏（一轮一次请求）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.menet.com.cn"
# 形如 <a href="/info/202610/202610120926162616_151284.shtml" ...>标题</a>
_ITEM_RE = re.compile(r'<a\s[^>]*href="(/info/\d{6}/\d+_\d+\.shtml)"[^>]*>(.*?)</a>', re.S)
# /info/YYYYMM/YYYYMMDDHHMMSS####_NNNN.shtml —— 精确到秒
_DT_RE = re.compile(r'/info/\d{6}/(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})')


class MenetScraper(BaseScraper):
    """米内网 — 医药行业垂直。"""

    source_id = "menet"
    source_name = "米内网"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME + "/", timeout=self.timeout)
        if not html:
            logger.warning("[menet] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, inner = m.group(1), m.group(2)
            title = clean_text(inner)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[menet] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            full = href if href.startswith("http") else _HOME + href
            dm = _DT_RE.search(href)
            published_at = datetime.now(BEIJING_TZ)
            if dm:
                try:
                    published_at = datetime(
                        int(dm.group(1)), int(dm.group(2)), int(dm.group(3)),
                        int(dm.group(4)), int(dm.group(5)), int(dm.group(6)),
                        tzinfo=BEIJING_TZ)
                except ValueError:
                    pass
            return NewsItem(
                source_id=self.source_id,
                source_item_id=full,
                title=title[:200],
                content=title[:2000],
                url=full,
                published_at=published_at,
                tags=["menet"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[menet] parse failed: {e}")
            return None
