"""
21财经（21世纪经济报道）抓取器 — 海外路透独家中文转载最快的国内财经媒体。

v2.10.43 新增（左总 2026-10-14："路透独家爆料，21财经是国内最早翻译转载"）：
  · **海外独家外盘消息的中文落点**：如"美欧银行监管机构加强 AI 风险审查"（路透 EXCLUSIVE）",
    财联社快讯流常常不收录，21财经会第一时间翻译转载；产业深度独家调查亦多。
  · 入口：栏目列表页 `https://www.21jingji.com/channel/politics`（宏观），服务端渲染。
    条目结构（观察自真实 HTML）：
      <a href="https://m.21jingji.com/article/20261014/herald/<id>.html"
         title="标题"> … <div class="title"><h2>标题</h2><p>摘要</p>
         <span>2小时前　　作者</span></div></a>
  · 时间：URL 带日期（`/article/YYYYMMDD/`）；页面给**相对时间**（"2小时前"），
    按抓取时刻折算（误差仅分钟级）。
  · ⚠️ 一轮一次请求，最不易触发风控。
"""

import re
from datetime import datetime, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, fetch_html, make_dt, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "https://www.21jingji.com/channel/politics"
# <a href="…/article/20261014/…" title="标题"> … <span>2小时前　　作者</span>
_ITEM_RE = re.compile(
    r'<a\s+href="(https?://[^"]*21jingji\.com/article/(\d{8})/[^"]+)"[^>]*\btitle="([^"]+)"[^>]*>'
    r'.*?<span>([^<]*)</span>', re.S)
_REL_RE = re.compile(r'(\d+)\s*(分钟|小时|天)前')


def _parse_rel_time(text: str, now: datetime) -> datetime | None:
    """把 "2小时前 / 30分钟前 / 1天前" 折算为绝对时间。"""
    m = _REL_RE.search(text or "")
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2)
    if unit == "分钟":
        return now - timedelta(minutes=n)
    if unit == "小时":
        return now - timedelta(hours=n)
    return now - timedelta(days=n)


class J21Scraper(BaseScraper):
    """21财经 — 宏观/产业深度 + 海外独家中文转载。"""

    source_id = "j21"
    source_name = "21财经"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[j21] 页面获取失败")
            return items
        seen: set[str] = set()
        for m in _ITEM_RE.finditer(html):
            href, ymd, title, timetext = m.group(1), m.group(2), clean_text(m.group(3)), m.group(4)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({"title": title, "url": href, "ymd": ymd, "rel": timetext})
        logger.info(f"[j21] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, url = raw["title"], raw["url"]
            now = datetime.now(BEIJING_TZ)
            published_at = _parse_rel_time(raw.get("rel", ""), now)
            if published_at is None:
                ymd = raw.get("ymd") or ""
                if len(ymd) == 8:
                    published_at = make_dt(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
            if published_at is None:
                published_at = now
            return NewsItem(
                source_id=self.source_id,
                source_item_id=url,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["j21"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[j21] parse failed: {e}")
            return None
