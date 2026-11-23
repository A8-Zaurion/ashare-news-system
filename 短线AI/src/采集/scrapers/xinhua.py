"""
新华财经（中国金融信息网）抓取器 — 官方通稿级快讯。

v2.10.40 新增（2026-10-14 左总："要把消息源增多，争夺一手消息，增加权威性"）
  · 实测**真独家率 100%**（vs 库内 5 源近 3 天 5424 条，15/15 全部没有）：
    含财联社漏掉的"海关总署：9月集成电路出口449.51亿美元，同比增长136%"等官方数据快讯。
  · 入口：首页 http://www.xinhua08.com/ —— **服务端渲染**，快讯为 /kx/detail/ 链接，
    每条形如 "<a href='//www.cnfin.com/kx/detail/YYYYMMDD/ID_1.html'>HH:MM 正文</a>"。
  · ⚠️ 频道页 /kx/ 返回 403、/kx/index.html 是 SPA 空壳 → 只能取首页最新 ~15 条快讯。
    实测新华财经快讯密度约 19 条/小时 ⇒ 盘后 600s 间隔（~3 条）容量充裕。
  · 时间：URL 里带日期（YYYYMMDD），正文前缀带时刻（HH:MM）→ 两者拼成 published_at。
"""

import re
from datetime import datetime, timezone, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))

_HOME = "http://www.xinhua08.com/"
_KX_RE = re.compile(
    r'href="(//www\.cnfin\.com/kx/detail/(\d{8})/(\d+)_1\.html)"[^>]*>(.*?)</a>',
    re.S)


class XinhuaScraper(BaseScraper):
    """新华财经快讯 — 官方通稿/宏观数据/部委消息的一手源。"""

    source_id = "xinhua"
    source_name = "新华财经"
    poll_interval_trading = 0        # 与其他源一致：盘中不抓（盘中消息不进选股窗口）
    poll_interval_after_hours = 600
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        """抓首页快讯。首页即全部（无翻页），一页即止。"""
        items: list[dict[str, Any]] = []
        status, html = await curl_get(_HOME, timeout=self.timeout,
                                      referer="http://www.xinhua08.com/")
        if status != 200 or not html:
            logger.warning(f"[xinhua] 首页获取失败 status={status}")
            return items

        seen: set[str] = set()
        for m in _KX_RE.finditer(html):
            href, date_s, item_id, raw_txt = m.group(1), m.group(2), m.group(3), m.group(4)
            if item_id in seen:
                continue
            seen.add(item_id)
            text = re.sub(r"<[^>]+>", " ", raw_txt)
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) < 8:
                continue
            items.append({"url": "http:" + href, "date": date_s,
                          "id": item_id, "text": text})

        logger.info(f"[xinhua] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            item_id = str(raw.get("id") or "")
            text = str(raw.get("text") or "").strip()
            date_s = str(raw.get("date") or "")
            if not item_id or not text:
                return None

            # 正文前缀 "HH:MM " → published_at（日期取自 URL）
            published_at = None
            body = text
            m = re.match(r"^(\d{1,2}):(\d{2})\s+(.*)$", text, re.S)
            if m and date_s:
                try:
                    published_at = datetime.strptime(
                        f"{date_s} {int(m.group(1)):02d}:{m.group(2)}",
                        "%Y%m%d %H:%M").replace(tzinfo=BEIJING_TZ)
                    body = m.group(3).strip()
                except ValueError:
                    pass
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)

            title = body[:100]
            if not title:
                return None

            return NewsItem(
                source_id=self.source_id,
                source_item_id=item_id,
                title=title,
                content=body[:2000],
                url=str(raw.get("url") or ""),
                published_at=published_at,
                tags=["flash", "xinhua"],
                importance=0,          # 0 = 交给 enricher 统一评分
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[xinhua] parse failed: {e}")
            return None
