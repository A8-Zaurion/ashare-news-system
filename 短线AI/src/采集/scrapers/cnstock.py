"""
上海证券报（上证智讯·快讯）抓取器 — 公司业绩/公告类硬快讯。

v2.10.41 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **三大证券报之一**（证监会指定披露媒体）→ 权威性高于商用快讯平台。
  · ⚠️ 踩坑：官网首页是 Next.js SSR，混着"专题/特刊/路演"，且快讯页 `/brief/` 是 SPA 空壳。
    ✅ 正确入口 = **"上证智讯"栏目页** https://www.cnstock.com/list/10031 ——
       SSR 内嵌 `__NEXT_DATA__` JSON：props.pageProps.data.pageInfo.list[]。
    实测该栏目全是硬快讯（"嘉元科技：前三季度净利润预增1196.60%到1318.92%"等）。
  · ⚠️ pubTime 是**相对时间**（"42分钟前"/"3小时前"/"2天前"），需按抓取时刻折算。
  · ⚠️ 一轮一次请求，降低风控。
"""

import json
import re
from datetime import datetime, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import fetch_html, BEIJING_TZ
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "https://www.cnstock.com"
_LIST_URL = f"{_ORIGIN}/list/10031"           # 上证智讯（快讯）
_NEXT_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


def _parse_rel_time(s: str, now: datetime) -> datetime | None:
    """把上证报的相对时间折算成绝对时间；无法识别返回 None。"""
    s = (s or "").strip()
    m = re.search(r'(\d+)\s*分钟前', s)
    if m:
        return now - timedelta(minutes=int(m.group(1)))
    m = re.search(r'(\d+)\s*小时前', s)
    if m:
        return now - timedelta(hours=int(m.group(1)))
    m = re.search(r'(\d+)\s*天前', s)
    if m:
        return now - timedelta(days=int(m.group(1)))
    if '刚刚' in s:
        return now
    # 绝对格式兜底 MM-DD HH:MM（如 "10-14 15:32"）→ 补当年
    m = re.match(r'(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})', s)
    if m:
        try:
            return datetime(now.year, int(m.group(1)), int(m.group(2)),
                            int(m.group(3)), int(m.group(4)), tzinfo=BEIJING_TZ)
        except ValueError:
            return None
    return None


class CnstockScraper(BaseScraper):
    """上海证券报·上证智讯 — 公司业绩/公告快讯。"""

    source_id = "cnstock"
    source_name = "上海证券报"
    poll_interval_trading = 0
    poll_interval_after_hours = 600
    timeout = 20

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        html = await fetch_html(_LIST_URL, timeout=self.timeout)
        if not html:
            logger.warning("[cnstock] 上证智讯页获取失败")
            return items
        m = _NEXT_RE.search(html)
        if not m:
            logger.warning("[cnstock] 未找到 __NEXT_DATA__")
            return items
        try:
            data = json.loads(m.group(1))
            lst = data["props"]["pageProps"]["data"]["pageInfo"]["list"]
        except Exception as e:
            logger.warning(f"[cnstock] NEXT_DATA 解析失败: {e}")
            return items
        seen: set[str] = set()
        for e in lst:
            cont_id = str(e.get("contId") or "")
            title = (e.get("name") or "").strip()
            if not cont_id or len(title) < 6 or cont_id in seen:
                continue
            seen.add(cont_id)
            items.append({
                "contId": cont_id,
                "title": title,
                "pubTime": e.get("pubTime") or "",
            })
        logger.info(f"[cnstock] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            cont_id, title = raw["contId"], raw["title"]
            now = datetime.now(BEIJING_TZ)
            published_at = _parse_rel_time(raw.get("pubTime", ""), now) or now
            url = f"{_ORIGIN}/commonDetail/{cont_id}"
            return NewsItem(
                source_id=self.source_id,
                source_item_id=cont_id,
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["cnstock"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[cnstock] parse failed: {e}")
            return None
