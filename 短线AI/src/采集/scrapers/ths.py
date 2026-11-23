"""
同花顺 7x24 快讯抓取器。

v2.9.51 新增（2026-10-01 评测）：个股公告+行业政策类增量明显 ——
2 个交易日（9/29~9/30）产出 A股政策/行业消息 156 条，
其中 117 条连财联社全量也没有。自带股票关联（stock/tags 字段），
对"消息 → 板块 → 个股"链路直接可用。

接口：news.10jqka.com.cn/tapp/news/push/stock/（page 翻页，20 条/页）
"""

import asyncio
from datetime import datetime, timezone, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


def _ctime_dt(v: Any) -> datetime | None:
    """把接口的 ctime（unix 秒，可能是字符串/毫秒）转成带时区 datetime。"""
    if not v:
        return None
    try:
        ts = int(float(v))
        if ts > 1e12:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=BEIJING_TZ)
    except (ValueError, TypeError, OSError):
        return None


class ThsScraper(BaseScraper):
    """同花顺快讯 — 个股公告与行业政策。"""

    source_id = "ths"
    source_name = "同花顺快讯"
    poll_interval_trading = 0        # v2.9.55：盘中**不抓**
    poll_interval_after_hours = 600  # v2.9.56：有深翻页兜底了
    timeout = 15
    referer = "https://news.10jqka.com.cn/"
    normal_page_sleep = 0.5          # v2.9.56：同花顺常规轮询原值（深翻页时自动放慢到 1.0s）

    async def fetch(self, pages: int | None = None) -> list[dict[str, Any]]:
        """抓取快讯列表。pages 为翻页页数（每页 20 条）。

        v2.9.56：**支持深翻页回溯**（与 sina/cls 同一约定）——orchestrator 追补时设
        `deep_until`（目标时间，北京时区）与 `deep_max_pages`，本方法递增 page 持续
        往前翻，翻到目标时间或达到页数上限即停。
        正常轮询（两个属性都没设）保持旧行为：**2 页**。

        ⚠️ 同花顺接口对首次/密集请求敏感，偶发返回空（2026-10-01 实测：
        服务启动后第一轮 fetched=0，第二轮即恢复 40 条）→ 单页带重试。
        """
        items: list[dict[str, Any]] = []

        max_pages = int(pages) if pages else (int(getattr(self, "deep_max_pages", 0) or 0) or 2)
        target = getattr(self, "deep_until", None)  # 北京时区 datetime 或 None

        for p in range(1, max(1, max_pages) + 1):
            lst = await self._fetch_page(p)
            if not lst:
                break
            items.extend(lst)

            # 已翻到目标时间（追补模式）→ 停止
            if target is not None:
                times = [t for t in (_ctime_dt(x.get("ctime")) for x in lst) if t]
                if times and min(times) <= target:
                    break

            if p < max_pages:
                await asyncio.sleep(self.page_sleep())

        return items

    async def _fetch_page(self, page: int, retries: int = 3) -> list[dict[str, Any]]:
        """抓单页，空结果自动重试（退避 2s / 4s）。"""
        url = ("https://news.10jqka.com.cn/tapp/news/push/stock/"
               f"?page={page}&tag=&track=website&pagesize=20")
        for attempt in range(retries):
            data = await curl_get_json(url, timeout=self.timeout, referer=self.referer)
            lst = (data.get("data") or {}).get("list") or []
            if lst:
                return lst
            if attempt < retries - 1:
                await asyncio.sleep(2.0 * (attempt + 1))
        return []

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            item_id = str(raw.get("id") or raw.get("seq") or "")
            if not item_id:
                return None

            title = str(raw.get("title") or "").strip()
            digest = str(raw.get("digest") or raw.get("short") or "").strip()
            content = digest or title
            if not title:
                title = content[:80]
            if not title:
                return None

            # ctime 是 unix 秒（字符串）
            published_at = _ctime_dt(raw.get("ctime"))
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)

            tags = ["fastnews"]
            for t in raw.get("tags") or []:
                if isinstance(t, dict) and t.get("name"):
                    tags.append(f"tag:{t['name']}")
            for s in raw.get("stock") or []:
                if isinstance(s, dict) and s.get("stockCode"):
                    tags.append(f"stock:{s['stockCode']}")

            importance = 5
            if str(raw.get("import") or "0") != "0":
                importance = 7
            for kw in ("重磅", "突发", "暴涨", "暴跌", "涨停", "跌停", "国常会", "国务院"):
                if kw in title:
                    importance = max(importance, 7)
                    break

            url = str(raw.get("url") or "")
            if not url:
                url = f"https://news.10jqka.com.cn/tapp/news/share/{item_id}/"

            return NewsItem(
                source_id=self.source_id,
                source_item_id=item_id,
                title=title[:200],
                content=content[:2000],
                url=url,
                published_at=published_at,
                tags=tags,
                importance=importance,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[ths] parse failed: {e}")
            return None
