"""
上海证券交易所（上交所）新闻动态抓取器 — 交易所动态 / 监管 / 市场制度。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **官方原发源**：交易所层面的规则修订、监管动向、市场制度一手发布。
  · 入口：关于本所-媒体中心-本所动态
    http://www.sse.com.cn/aboutus/mediacenter/hotandd/
  · 条目形如
      <dd><span>2026-09-24</span><a href="/aboutus/mediacenter/hotandd/c/c_20260924_10833301.shtml" title="标题">标题</a></dd>
    → 日期取自前置 <span>（或 URL 的 c_YYYYMMDD_）。
  · ⚠️ 首页含"债券/REITs 一件事"等导航链接（//one.sse.com.cn/），
    用 <dd> 包裹结构过滤掉，只保留本所动态条目。
  · ⚠️ 只抓首屏（一轮一次请求），降低风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.sse.com.cn"
_HOME = f"{_ORIGIN}/aboutus/mediacenter/hotandd/"
# <dd> <span>2026-09-24</span> <a href="/aboutus/mediacenter/hotandd/c/c_xxx.shtml" title="...">标题</a> </dd>
_ITEM_RE = re.compile(
    r'<dd>\s*<span>\s*(\d{4})-(\d{2})-(\d{2})\s*</span>\s*'
    r'<a href="(/aboutus/mediacenter/hotandd/c/[^"]+)"[^>]*>\s*(.*?)\s*</a>', re.S)


class SseScraper(BaseScraper):
    """上交所本所动态 — 交易所规则 / 监管动向。"""

    source_id = "sse"
    source_name = "上交所"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800  # 交易所动态更新慢，30 分钟一次
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[sse] 本所动态页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href = m.group(4)
            ymd = (m.group(1), m.group(2), m.group(3))
            title = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', m.group(5) or '')).strip()
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title, "ymd": ymd})
        logger.info(f"[sse] 抓取完成: fetched={len(items)}")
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
                tags=["sse"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[sse] parse failed: {e}")
            return None
