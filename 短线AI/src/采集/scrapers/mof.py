"""
财政部抓取器 — 财政新闻（官方原发）。

v2.10.42 新增（左总 2026-10-14："争夺一手消息，增加权威性"）：
  · **官方原发源** —— 财政政策 / 国债发行 / 财政收支数据的第一时间权威口径；
    媒体转载均源于此，抓原发可抢时效、免二次加工失真。
  · 入口：财政新闻列表 https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/ —— 服务端渲染，
    条目形如
      <li><a href="./202610/t20261014_4002757.htm" title='标题' target="_blank">…</a><span>2026-10-14</span></li>
    → **URL 带日期**（t+YYYYMMDD）、`<span>` 亦给日期，取 URL（更可靠）。
  · ⚠️ 只保留本站相对路径条目（`./202610/t…htm` = 中央财政新闻），自动滤掉
    地方监管局外链（如 `http://zj.mof.gov.cn/…` 的"某监管局工作动态"，与 A 股题材无关）。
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

_HOME = "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/"
_ITEM_RE = re.compile(
    r'<li><a href="(\./\d{6}/t(\d{4})(\d{2})(\d{2})_\d+\.htm)"[^>]*>.*?</a>', re.S)
_TITLE_RE = re.compile(r"\btitle=['\"]([^'\"]+)['\"]")


class MofScraper(BaseScraper):
    """财政部财政新闻。"""

    source_id = "mof"
    source_name = "财政部"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 1800  # 官方源更新慢 → 长间隔（与统计局/上交所一致）
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[mof] 列表页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, y, mo, d = m.group(1), m.group(2), m.group(3), m.group(4)
            tm = _TITLE_RE.search(m.group(0))
            title = clean_text(tm.group(1)) if tm else ""
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            items.append({
                "href": urljoin(_HOME, href),
                "title": title,
                "ymd": (int(y), int(mo), int(d)),
            })
        logger.info(f"[mof] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            published_at = make_dt(*raw["ymd"])
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["mof"],
                importance=0,
                raw_json={"href": href, "title": title, "ymd": list(raw["ymd"])},
            )
        except Exception as e:
            logger.error(f"[mof] parse failed: {e}")
            return None
