"""
国家统计局抓取器 — 宏观数据原发（CPI/PPI/工业增加值/社零/投资等）。

v2.10.40 新增（左总 2026-10-14："增加权威性"）：
  · 实测**独家率 100%**（21 条全部库内 6 源没有），含
    "2026年9月份居民消费价格同比上涨0.9%""9月工业生产者出厂价格同比上涨5.0%"等**权威原发数据**。
  · **官方原发**：发布即权威口径，商用快讯平台的二次转载常有偏差/延迟。
  · 入口：https://www.stats.gov.cn/sj/zxfb/（最新发布），条目形如
      <a href="./202610/t20261014_1965477.html">2026年9月份居民消费价格同比上涨0.9%</a>
    → 日期取自 URL（tYYYYMMDD）；**列表页不给时刻** → 用抓取时刻的时分兜底
      （宏观数据多在上午 9:30 发布，当日条目 age≈0 正常入库；往日条目 age≈24h 被盘后过滤自然挡住）。
  · ⚠️ 更新频率低（一天几条）→ 用**更长间隔**（1800s），进一步降低请求量。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_LIST = "https://www.stats.gov.cn/sj/zxfb/"
_BASE = "https://www.stats.gov.cn/sj/zxfb/"
_ITEM_RE = re.compile(
    r'<a[^>]+href="(\./\d{6}/t(\d{4})(\d{2})(\d{2})_\d+\.html)"[^>]*>(.*?)</a>', re.S)


class StatsGovScraper(BaseScraper):
    """国家统计局 — 宏观数据原发。"""

    source_id = "stats"
    source_name = "国家统计局"
    poll_interval_trading = 0        # 盘中不抓
    poll_interval_after_hours = 1800  # 官方源更新慢 → 30 分钟一轮（请求量更少，更稳）
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_LIST, timeout=self.timeout)
        if not html:
            logger.warning("[stats] 列表页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            rel, y, mo, d, raw = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            title = clean_text(raw)
            if len(title) < 8:
                continue
            href = _BASE + rel[2:] if rel.startswith("./") else rel
            if href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title, "ymd": (y, mo, d)})
        logger.info(f"[stats] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            y, mo, d = raw["ymd"]
            published_at = make_dt(int(y), int(mo), int(d))   # 时刻用抓取时刻兜底
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["stats", "macro"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[stats] parse failed: {e}")
            return None
