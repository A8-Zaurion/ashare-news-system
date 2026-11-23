"""
华尔街见闻抓取器 — 宏观+国际联动，API无需签名。
"""

import asyncio
import time
from datetime import datetime, timezone, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


def _display_dt(v: Any) -> datetime | None:
    """把接口的 display_time（unix 秒）转成带时区 datetime。"""
    try:
        ts = int(v or 0)
    except (ValueError, TypeError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, tz=BEIJING_TZ)


class WallstreetcnScraper(BaseScraper):
    """华尔街见闻 — 快讯+热门文章。"""

    source_id = "wallstreetcn"
    source_name = "华尔街见闻"
    poll_interval_trading = 0        # v2.9.55：盘中**不抓**
    poll_interval_after_hours = 600  # v2.9.54：300 → 600（v2.9.56：已有深翻页兜底）
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        """抓取快讯 + 热门文章。

        v2.9.56：**快讯支持深翻页回溯**（与 sina/cls 同一约定）——orchestrator 追补时
        设 `deep_until`（目标时间，北京时区）与 `deep_max_pages`，本方法用 cursor
        持续往前翻，翻到目标时间或达到页数上限即停。
        正常轮询（两个属性都没设）保持旧行为：**只抓首屏**（1 页）。
        """
        items: list[dict[str, Any]] = []

        max_pages = int(getattr(self, "deep_max_pages", 0) or 0) or 1
        target = getattr(self, "deep_until", None)  # 北京时区 datetime 或 None
        cursor = None

        # 快讯（lives）
        for i in range(max(1, max_pages)):
            url = ("https://api-one.wallstcn.com/apiv1/content/lives?"
                   "channel=global-channel&client=pc&limit=20")
            url += f"&cursor={cursor}" if cursor else "&first_page=true"
            data = await curl_get_json(url, timeout=self.timeout)
            dd = data.get("data") or {}
            lives = dd.get("items") or []
            if not lives:
                break
            for item in lives:
                item["_type"] = "flash"
                items.append(item)

            # 已翻到目标时间（追补模式）→ 停止
            if target is not None:
                times = [t for t in (_display_dt(x.get("display_time")) for x in lives) if t]
                if times and min(times) <= target:
                    break

            cursor = dd.get("next_cursor")
            if not cursor:
                break
            if i < max_pages - 1:
                await asyncio.sleep(self.page_sleep())

        # 热门文章（重要新闻）—— 只在常规轮询时取（追补模式跳过：它是"当前热榜"、
        # 与时间序列无关，翻页补历史时重复取只会灌进一堆同一条）
        if target is None:
            data = await curl_get_json(
                "https://api-one.wallstcn.com/apiv1/content/articles/hot?"
                "period=all&limit=10",
                timeout=self.timeout,
            )
            day_items = data.get("data", {}).get("day_items", [])
            for item in day_items:
                item["_type"] = "article"
                items.append(item)

        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            item_type = raw.get("_type", "flash")

            if item_type == "flash":
                item_id = str(raw.get("id", time.time()))
                title = raw.get("title", raw.get("content_text", ""))
                content = raw.get("content_text", title)
                # 取前100字做标题
                if not title or title == content:
                    title = (content or "")[:80]

                published_at = None
                display_time = raw.get("display_time", 0)
                if display_time > 0:
                    published_at = datetime.fromtimestamp(display_time, tz=BEIJING_TZ)

                url = raw.get("uri", "")
                if url and not url.startswith("http"):
                    url = f"https://wallstreetcn.com{url}"

                importance = 5
                for kw in ["突发", "紧急", "重磅", "暴跌", "暴涨", "熔断"]:
                    if kw in (title + content):
                        importance = 7
                        break

                tags = ["flash", "macro"]
                channels = raw.get("channels", [])
                if isinstance(channels, list):
                    tags.extend([str(c) for c in channels[:3]])

            else:  # article
                item_id = str(raw.get("id", time.time()))
                title = raw.get("title", "")
                content = raw.get("content_text", raw.get("title", ""))

                published_at = None
                display_time = raw.get("display_time", 0)
                if display_time > 0:
                    published_at = datetime.fromtimestamp(display_time, tz=BEIJING_TZ)

                url = raw.get("uri", "")
                if url and not url.startswith("http"):
                    url = f"https://wallstreetcn.com{url}"

                importance = 6
                tags = ["article", "macro"]

            if published_at is None:
                published_at = datetime.now(timezone.utc)

            return NewsItem(
                source_id=self.source_id,
                source_item_id=item_id,
                title=str(title)[:200],
                content=str(content)[:2000],
                url=url if url else None,
                published_at=published_at,
                tags=tags,
                importance=min(importance, 10),
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[wallstreetcn] parse failed: {e}")
            return None
