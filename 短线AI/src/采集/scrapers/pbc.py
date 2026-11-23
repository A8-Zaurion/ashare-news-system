"""
中国人民银行（央行）新闻发布抓取器 — 货币政策 / 金融数据 / 公开市场。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **官方原发源**：央行公告是所有财经媒体的转载源头，一手且权威。
  · 入口：沟通交流-新闻发布 http://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html
  · 条目形如
      <a href="/goutongjiaoliu/113456/113469/2026101415422529740/index.html" title="标题">
    → **URL 前 14 位 = YYYYMMDDHHMMSS 秒级时间戳**（如 20261014154225 → 2026-10-14 15:42:25）
    → 无需看正文，精度到秒，最干净的时间来源。
  · ⚠️ 只抓首屏（一轮一次请求），降低风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.pbc.gov.cn"
_HOME = f"{_ORIGIN}/goutongjiaoliu/113456/113469/index.html"
# href="/goutongjiaoliu/113456/113469/2026101415422529740/index.html" ... title="..."
# ⚠️ \b 必须有：页面里还有 istitle="true" 属性，贪婪匹配会把它当成 title 抓成 "true"
_ITEM_RE = re.compile(
    r'<a href="(/goutongjiaoliu/\d+/\d+/(\d{14})\d*/index\.html)"[^>]*\btitle="([^"]*)"')


class PbcScraper(BaseScraper):
    """央行新闻发布 — 货币政策 / 金融数据 / 公开市场操作。"""

    source_id = "pbc"
    source_name = "央行"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 900  # 政策源更新不频繁，15 分钟一次足够
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[pbc] 新闻发布页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, ts, title = m.group(1), m.group(2), m.group(3).strip()
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "ts": ts, "title": title})
        logger.info(f"[pbc] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            href, ts, title = raw["href"], raw["ts"], raw["title"]
            published_at = None
            try:
                published_at = datetime(
                    int(ts[0:4]), int(ts[4:6]), int(ts[6:8]),
                    int(ts[8:10]), int(ts[10:12]), int(ts[12:14]),
                    tzinfo=BEIJING_TZ,
                )
            except (ValueError, IndexError):
                published_at = datetime.now(BEIJING_TZ)
            url = href if href.startswith("http") else _ORIGIN + href
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["pbc"],
                importance=0,          # 交给 enricher 统一评分
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[pbc] parse failed: {e}")
            return None
