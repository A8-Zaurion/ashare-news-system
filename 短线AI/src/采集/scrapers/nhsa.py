"""
国家医疗保障局（NHSA）抓取器 — 医药 / 医保政策的一手发布。

v2.10.44 新增（左总 2026-10-14 追问"还有没有值得加的源"）：
  · **医药板块（创新药 / 医疗器械 / 医疗服务）的政策源头**：医保支付方式改革
    （DRG/DIP）、医疗服务价格项目、药品耗材集采、长期护理保险等规章与通知。
  · 入口：`http://www.nhsa.gov.cn/col/col104/index.html`（政策文件栏目，服务器渲染）。
    条目：`<a href="/art/2026/9/15/art_104_22141.html" title="标题">`
    ⚠️ 该页用 `<record><![CDATA[ … ]]>` 包裹列表，正则需宽松、不要依赖固定标签。
  · 时间：URL `/art/YYYY/M/D/` 段（**只有日期**）→ make_dt 用抓取时刻兜底（日期准即可）。
  · ⚠️ 一轮一次请求，低频（医保政策发布不密集）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, make_dt, fetch_html, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.nhsa.gov.cn"
_HOME = _ORIGIN + "/col/col104/index.html"
_ITEM_RE = re.compile(
    r'<a\s+href="(/art/(\d{4})/(\d{1,2})/(\d{1,2})/art_\d+_\d+\.html)"[^>]*\btitle="([^"]+)"')


class NhsaScraper(BaseScraper):
    """国家医疗保障局 — 医药/医保政策。"""

    source_id = "nhsa"
    source_name = "国家医保局"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[nhsa] 页面获取失败")
            return items
        seen: set[str] = set()
        for m in _ITEM_RE.finditer(html):
            href, title = m.group(1), clean_text(m.group(5))
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({
                "title": title,
                "url": _ORIGIN + href,
                "y": m.group(2), "m": m.group(3), "d": m.group(4),
            })
        logger.info(f"[nhsa] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, url = raw["title"], raw["url"]
            published_at = None
            try:
                published_at = make_dt(int(raw["y"]), int(raw["m"]), int(raw["d"]))
            except (ValueError, KeyError):
                pass
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=url,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["nhsa"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[nhsa] parse failed: {e}")
            return None
