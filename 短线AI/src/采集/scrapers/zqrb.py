"""
证券日报抓取器 — 个股/产业硬新闻。

v2.10.40 新增（左总 2026-10-14："把消息源增多，争夺一手消息"）：
  · 实测**独家率 82%**（首页 84 条中 69 条库内 6 源没有），含
    "算力租赁业务首单落地 申昊科技子公司斩获3.36亿元智算项目长约""新希望前三季度商品猪
    销售收入129.75亿元""千问发布三款AI穿戴个人智能体硬件"等**个股/产业催化**。
  · **三大证券报之一**（证监会指定披露媒体）。
  · 入口：首页 http://www.zqrb.cn/ —— 服务端渲染，条目形如
      <a href="http://www.zqrb.cn/gscy/gongsi/2026-10-14/A1791967853822.html">标题</a>
    → **日期取自 URL、时刻取自 ID 前 10 位（unix 秒）**，可精确到秒。
      （实测 `A1791967853822` → 1791967853 → 2026-10-14 16:50:53 ✅ 与 URL 日期吻合）
  · ⚠️ http（非 https）；实测 https 会被代理拦 502，http 正常。只抓首屏。
"""

import re
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, clean_text, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_HOME = "http://www.zqrb.cn/"
_ITEM_RE = re.compile(
    r'<a[^>]+href="(http://www\.zqrb\.cn/[^"]+?\.html)"[^>]*>(.*?)</a>', re.S)
_TS_RE = re.compile(r'/A(\d{10})')
_DATE_RE = re.compile(r'/(\d{4})-(\d{2})-(\d{2})/')


class ZqrbScraper(BaseScraper):
    """证券日报 — 个股/产业硬新闻。"""

    source_id = "zqrb"
    source_name = "证券日报"
    poll_interval_trading = 0        # 盘中不抓
    poll_interval_after_hours = 600
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        html = await fetch_html(_HOME, timeout=self.timeout)
        if not html:
            logger.warning("[zqrb] 首页获取失败")
            return items
        for m in _ITEM_RE.finditer(html):
            href, raw = m.group(1), m.group(2)
            title = clean_text(raw)
            if len(title) < 8 or href in seen:
                continue
            seen.add(href)
            ts = _TS_RE.search(href)
            items.append({"href": href, "title": title,
                          "ts": ts.group(1) if ts else ""})
        logger.info(f"[zqrb] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href = raw["title"], raw["href"]
            published_at = None
            ts = raw.get("ts") or ""
            if ts:
                try:
                    published_at = datetime.fromtimestamp(int(ts), tz=BEIJING_TZ)
                except (ValueError, OSError):
                    pass
            if published_at is None:
                m = _DATE_RE.search(href)
                if m:
                    try:
                        published_at = datetime(int(m.group(1)), int(m.group(2)),
                                                int(m.group(3)), 12, 0, tzinfo=BEIJING_TZ)
                    except ValueError:
                        pass
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)

            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["zqrb"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[zqrb] parse failed: {e}")
            return None
