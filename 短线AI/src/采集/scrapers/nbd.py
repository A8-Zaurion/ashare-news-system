"""
每日经济新闻抓取器 — 首页文章流（宏观 / 金融 / 公司 / 独家）。

v2.10.42 新增（左总 2026-10-14："把消息源增多，争夺一手消息"）：
  · 市场化财经媒体头部之一，**独家报道多**（实测含"独家｜绿城中国前主席张亚东涉嫌受贿案
    细节曝光""央行：9月末M2余额359.63万亿 同比+7.2%"等）。
  · 入口：首页 https://www.nbd.com.cn/ —— 文章链接形如
      <a href="https://www.nbd.com.cn/articles/2026-10-14/4604167.html" title="标题">…
    → **URL 直接带日期** `/articles/YYYY-MM-DD/NNNN.html`（无时刻 → 当前时刻兜底）。
  · 只保留 `/articles/日期/ID.html` 形态（自动滤掉首页的地方广告 / 专题 / 外链）。
  · ⚠️ 只抓首屏（不做深翻页）：一轮一次请求，最不容易触发风控。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, date_from_href, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.nbd.com.cn/"
# group1 = 开始标签属性串（可能含 title），group2 = href，group3 = <a> 内容
_ITEM_RE = re.compile(
    r'<a\s([^>]*href="(https?://www\.nbd\.com\.cn/articles/\d{4}-\d{2}-\d{2}/\d+\.html)"[^>]*)>(.*?)</a>',
    re.S)
_TITLE_ATTR_RE = re.compile(r'\btitle="([^"]+)"')


class NbdScraper(BaseScraper):
    """每日经济新闻首页文章流。"""

    source_id = "nbd"
    source_name = "每日经济新闻"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 600
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[nbd] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            attrs, href, inner = m.group(1), m.group(2), m.group(3)
            tm = _TITLE_ATTR_RE.search(attrs)
            title = clean_text(tm.group(1)) if tm else clean_text(inner)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"href": href, "title": title})
        logger.info(f"[nbd] 抓取完成: fetched={len(items)}")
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
                tags=["nbd"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[nbd] parse failed: {e}")
            return None
