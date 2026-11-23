"""
东方财富 7x24 快讯抓取器。

v2.9.51 新增（2026-10-01 评测）：政策/行业类增量最大的候选源 ——
2 个交易日（9/29~9/30）产出 A股政策/行业消息 211 条，
其中 144 条连财联社全量也没有（2 源拿不到）。

接口：np-listapi.eastmoney.com/comm/web/getFastNewsList（sortEnd 游标翻页，20 条/页）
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


def _show_time(v: Any) -> datetime | None:
    """把接口的 showTime 字符串（北京时间）转成带时区 datetime；失败返回 None。"""
    if isinstance(v, str) and v:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(v, fmt).replace(tzinfo=BEIJING_TZ)
            except ValueError:
                continue
    return None


class EastmoneyScraper(BaseScraper):
    """东方财富快讯 — 政策/行业覆盖最全。"""

    source_id = "eastmoney"
    source_name = "东方财富快讯"
    poll_interval_trading = 0        # v2.9.55：盘中**不抓**
    poll_interval_after_hours = 600  # v2.9.54：300 → 600（v2.9.56：已有深翻页兜底）
    timeout = 15
    referer = "https://kuaixun.eastmoney.com/"

    async def fetch(self, pages: int | None = None) -> list[dict[str, Any]]:
        """抓取快讯列表。pages 为翻页页数（每页 20 条）。

        v2.9.56：**支持深翻页回溯**（与 sina/cls 同一约定）——orchestrator 追补时设
        `deep_until`（目标时间，北京时区）与 `deep_max_pages`，本方法用 sortEnd 游标
        持续往前翻，翻到目标时间或达到页数上限即停。
        正常轮询（两个属性都没设）保持旧行为：**2 页**（首屏 + 次屏）。
        """
        items: list[dict[str, Any]] = []
        sort_end = ""

        max_pages = int(pages) if pages else (int(getattr(self, "deep_max_pages", 0) or 0) or 2)
        target = getattr(self, "deep_until", None)  # 北京时区 datetime 或 None

        for i in range(max(1, max_pages)):
            url = ("https://np-listapi.eastmoney.com/comm/web/getFastNewsList?"
                   "client=web&biz=web_724&fastColumn=102"
                   f"&sortEnd={sort_end}&pageSize=20&req_trace={int(time.time() * 1000) + i}")
            data = await curl_get_json(url, timeout=self.timeout, referer=self.referer)
            dd = data.get("data") or {}
            lst = dd.get("fastNewsList") or dd.get("list") or []
            if not lst:
                break
            items.extend(lst)

            # 已翻到目标时间（追补模式）→ 停止
            if target is not None:
                times = [t for t in (_show_time(x.get("showTime")) for x in lst) if t]
                if times and min(times) <= target:
                    break

            new_end = str(dd.get("sortEnd") or "")
            if not new_end or new_end == sort_end:
                break
            sort_end = new_end
            if i < max_pages - 1:
                await asyncio.sleep(self.page_sleep())

        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            item_id = str(raw.get("code") or raw.get("realSort") or "")
            if not item_id:
                return None

            title = str(raw.get("title") or "").strip()
            summary = str(raw.get("summary") or "").strip()
            content = summary or title
            if not title:
                title = content[:80]
            if not title:
                return None

            # 时间："2026-10-01 22:06:09"（北京时间字符串）
            published_at = _show_time(raw.get("showTime"))
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)

            tags = ["fastnews"]
            for s in raw.get("stockList") or []:
                if isinstance(s, dict):
                    code = s.get("code") or s.get("stockCode")
                    if code:
                        tags.append(f"stock:{code}")

            importance = 5
            for kw in ("重磅", "突发", "暴涨", "暴跌", "涨停", "跌停", "国常会", "国务院"):
                if kw in title:
                    importance = 7
                    break

            # ══ v2.10.63（2026-10-17）：接口**没有 uniqueUrl 字段**，原来回退到列表页
            #    `kuaixun.eastmoney.com/7_24.html`，导致 397 条 URL 全一样（唯一率 0%），
            #    补正文全被"同一页"挡住。实测详情页格式 = finance.eastmoney.com/a/{code}.html（200）。
            url = str(raw.get("uniqueUrl") or "").strip()
            if not url:
                url = f"https://finance.eastmoney.com/a/{item_id}.html"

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
            logger.error(f"[eastmoney] parse failed: {e}")
            return None
