"""
国务院国资委（SASAC）抓取器 — 中央企业动态 / 国企改革的一手发布。

v2.10.44 新增（左总 2026-10-14 追问"还有没有值得加的源"）：
  · **央企 / 中特估 / 国企改革板块的官方源头**：央企合作签约、重大工程开工、
    国资委会议（如"国资委与中国科学院签署重大合作项目""三峡水运新通道开工"）。
  · 入口：`http://www.sasac.gov.cn/`（首页，服务器渲染）。
    条目：`<li><a href="n2588025/n2588119/c36054667/content.html" …>标题</a>
            <span>[10-13]</span></li>`
    ⚠️ 首页混有 gov.cn 转载（习近平新闻）→ **只取 sasac.gov.cn 自身链接**。
  · 时间：`<span>[MM-DD]</span>`（**无年份**）→ 按当年补全；日期跨年场景极少，可接受。
  · ⚠️ 一轮一次请求。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, make_dt, fetch_html, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "http://www.sasac.gov.cn"
_HOME = _ORIGIN + "/"
# <li><a href="…/content.html" target="_blank"> 标题 </a><span>[MM-DD]</span></li>
_ITEM_RE = re.compile(
    r'<a\s+href="((?:https?://www\.sasac\.gov\.cn/)?[\w/]*c\d+/content\.html)"[^>]*>\s*(.*?)</a>\s*'
    r'<span>\[(\d{2})-(\d{2})\]</span>', re.S)


class SasacScraper(BaseScraper):
    """国务院国资委 — 央企动态/国企改革。"""

    source_id = "sasac"
    source_name = "国资委"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[sasac] 页面获取失败")
            return items
        seen: set[str] = set()
        for m in _ITEM_RE.finditer(html):
            href, title = m.group(1), clean_text(m.group(2))
            if len(title) < 6 or href in seen:
                continue
            url = href if href.startswith("http") else _ORIGIN + "/" + href.lstrip("/")
            if url in seen:
                continue
            seen.add(href)
            seen.add(url)
            items.append({"title": title, "url": url, "mm": m.group(3), "dd": m.group(4)})
        logger.info(f"[sasac] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, url = raw["title"], raw["url"]
            year = datetime.now(BEIJING_TZ).year
            published_at = None
            try:
                published_at = make_dt(year, int(raw["mm"]), int(raw["dd"]))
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
                tags=["sasac"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[sasac] parse failed: {e}")
            return None
