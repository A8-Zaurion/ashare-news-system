"""
中证网（中国证券报）抓取器 — 产业/公司/ETF 快讯。

v2.10.40 新增（左总 2026-10-14："把消息源增多，争夺一手消息，增加权威性"）：
  · 实测**独家率 69%**（首页 70 条中 48 条库内 6 源没有），含
    "绳驱AI机器人星尘智能完成10亿元新一轮融资""海智智造：AI 与制造网络结合"等产业/公司硬新闻。
  · **三大证券报之一**（证监会指定披露媒体）→ 权威性高于商用快讯平台。
  · 入口：首页 https://www.cs.com.cn/ —— 服务端渲染，条目形如
      <li><em>10:59</em><a href="https://www.cs.com.cn/.../2026/10/14/detail_xxx">标题</a></li>
    → 时刻取自 `<em>`、日期取自 URL → 拼出精确到分的 published_at。
  · ⚠️ 只抓首屏（不做深翻页）：一轮一次请求，最不容易触发风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import (
    fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ,
)
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.cs.com.cn/"
_ITEM_RE = re.compile(
    r'<li>\s*<em>(\d{1,2}:\d{2})</em>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)


class CsNewsScraper(BaseScraper):
    """中证网快讯 — 产业/公司/ETF。"""

    source_id = "csm"
    source_name = "中证网"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 600
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[csm] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            hhmm, href, raw = m.group(1), m.group(2), m.group(3)
            title = clean_text(raw)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"hhmm": hhmm, "href": href, "title": title})
        logger.info(f"[csm] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href, hhmm = raw["title"], raw["href"], raw["hhmm"]
            hh, mm = hhmm.split(":")
            d = date_from_href(href, [r'/(\d{4})/(\d{2})/(\d{2})/', r'(\d{4})(\d{2})(\d{2})'])
            published_at = make_dt(*d, hh, mm) if d else None
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["csm"],
                importance=0,          # 交给 enricher 统一评分
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[csm] parse failed: {e}")
            return None
