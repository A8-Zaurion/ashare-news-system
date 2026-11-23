"""
证券时报抓取器 — 首页快讯栏（业绩预告 / 公司动态 / 宏观快讯）。

v2.10.42 新增（左总 2026-10-14："把消息源增多，争夺一手消息，增加权威性"）：
  · **三大证券报之一**（证监会指定披露媒体）—— 补全"中证网(中国证券报)/证券日报/
    上海证券报"之外的**最后一块拼图**。实测首页快讯栏含
    "建投能源：前三季度净利润同比预降约55.79%""央行最新发布：前三季度社融增量超27万亿"
    "比亚迪、吉利、奇瑞集体声明"等硬料，权威性高于商用快讯平台。
  · 入口：首页 https://www.stcn.com/ —— 快讯栏形如
      <li><span>19:06</span><a href="/article/detail/4218723.html" title="标题">…</a></li>
    → 时刻取自 `<span>`（当天 HH:MM），URL 纯数字 ID **不含日期** → 用"当前抓取时刻"的
      日期兜底（与新华财经同口径；盘后轮询均在同一天内，不会跨日）。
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

_HOME = "https://www.stcn.com/"
_ITEM_RE = re.compile(
    r'<li>\s*<span>(\d{1,2}:\d{2})</span>\s*<a[^>]+href="([^"]+)"[^>]*title="([^"]+)"', re.S)


class StcnScraper(BaseScraper):
    """证券时报首页快讯。"""

    source_id = "stcn"
    source_name = "证券时报"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 600
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[stcn] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            hhmm, href, title = m.group(1), m.group(2), clean_text(m.group(3))
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"hhmm": hhmm, "href": urljoin(_HOME, href), "title": title})
        logger.info(f"[stcn] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href, hhmm = raw["title"], raw["href"], raw["hhmm"]
            hh, mm = hhmm.split(":")
            now = datetime.now(BEIJING_TZ)
            published_at = make_dt(now.year, now.month, now.day, hh, mm) or now
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["stcn"],
                importance=0,          # 交给 enricher 统一评分
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[stcn] parse failed: {e}")
            return None
