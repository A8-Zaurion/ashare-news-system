"""
农业农村部（MOA）抓取器 — 农产品价格 / 生猪价格 / 农业政策的一手发布。

v2.10.44 新增（左总 2026-10-14 追问"还有没有值得加的源"）：
  · **农业板块（猪周期 / 种业 / 农产品）的官方源头**："农产品批发价格 200 指数"、
    "生猪和猪肉价格"周度/日度发布，以及农业政策（如"智慧农业标准制修订"）。
  · 入口（列表页，均 URL 直带日期 `tYYYYMMDD_ID.htm`）：
      `http://www.moa.gov.cn/xw/zxfb/`（最新发布，含价格指数）
      `http://www.moa.gov.cn/xw/zwdt/`（政务动态，含工作会谈/会议）
    条目：`<a href='./YYYYMM/tYYYYMMDD_ID.htm' title='标题'>`
  · 时间：URL 的 `tYYYYMMDD_` 段（**只有日期**，无时刻 → 取 09:00 兜底，避免误判隔夜）。
  · ⚠️ 一轮两次请求（两个栏目），低频（农业发布不密集）。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, make_dt, fetch_html, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_PAGES = [
    ("http://www.moa.gov.cn/xw/zxfb/", "http://www.moa.gov.cn/xw/zxfb/"),
    ("http://www.moa.gov.cn/xw/zwdt/", "http://www.moa.gov.cn/xw/zwdt/"),
]
# <a href='./202610/t20261014_6488601.htm' title='标题'>  （也可能用双引号）
_ITEM_RE = re.compile(
    r"href=['\"](\.?/?\d{6}/t(\d{8})_\d+\.htm)['\"][^>]*title=['\"]([^'\"]*)['\"]")
_DATE_RE = re.compile(r"t(\d{4})(\d{2})(\d{2})_")


class MoaScraper(BaseScraper):
    """农业农村部 — 农产品价格 / 生猪价格 / 农业政策。"""

    source_id = "moa"
    source_name = "农业农村部"
    poll_interval_trading = 0
    poll_interval_after_hours = 1800
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for url, base in _PAGES:
            html = await fetch_html(url, timeout=self.timeout)
            if not html:
                logger.warning(f"[moa] 页面获取失败 {url}")
                continue
            for m in _ITEM_RE.finditer(html):
                href, ymd, title = m.group(1), m.group(2), clean_text(m.group(3))
                if len(title) < 6:
                    continue
                full = href.lstrip("./") if href.startswith(".") else href
                full_url = base + full if not full.startswith("http") else full
                if full_url in seen:
                    continue
                seen.add(full_url)
                items.append({"title": title, "url": full_url, "ymd": ymd})
        logger.info(f"[moa] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, url = raw["title"], raw["url"]
            ymd = raw.get("ymd") or ""
            published_at = make_dt(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8])) if len(ymd) == 8 else None
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=url,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["moa"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[moa] parse failed: {e}")
            return None
