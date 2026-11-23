"""
新浪财经滚动新闻抓取器 — 无需签名，稳定可靠。
"""

import time
from datetime import datetime, timezone, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


class SinaFinanceScraper(BaseScraper):
    """新浪财经滚动新闻抓取器。

    API 不需要签名，比 CLS 更稳定。
    每30秒轮询，替代 CLS 的快讯功能。
    """

    source_id = "sina"
    source_name = "新浪财经"
    poll_interval_trading = 0        # v2.9.55：盘中**不抓**（盘中消息不进选股窗口）
    poll_interval_after_hours = 600  # v2.9.54：300 → 600（v2.9.56：已有深翻页兜底）
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        """获取新浪财经滚动新闻。

        v2.7.84：支持深翻页回溯——orchestrator 开机追补时设 `deep_until`（目标时间）
        与 `deep_max_pages`，本方法递增 page 持续往前翻，直到翻到目标时间或达到
        页数上限。修复"开机晚 → 只抓最新一页 → 隔夜窗口没消息 → 选股0票"。
        正常轮询（未设深翻页）保持旧行为：第一个有数据的频道第 1 页。
        """
        import asyncio

        items: list[dict[str, Any]] = []
        max_pages = int(getattr(self, "deep_max_pages", 0) or 0) or 1
        target = getattr(self, "deep_until", None)  # 北京时区 datetime 或 None

        # 滚动新闻 API (lid=2509 = A股频道)
        for lid in ["2509", "2510", "2511"]:  # 不同频道
            try:
                for page in range(1, max_pages + 1):
                    url = (
                        f"https://feed.mix.sina.com.cn/api/roll/get?"
                        f"pageid=153&lid={lid}&k=&num=20&page={page}"
                    )
                    data = await curl_get_json(url, timeout=self.timeout)
                    result = data.get("result", {})
                    news_list = result.get("data", []) or []
                    if not news_list:
                        break
                    for item in news_list:
                        item["_lid"] = lid
                        items.append(item)

                    # 已翻到目标时间（追补模式）→ 停止
                    if target is not None:
                        oldest = min((int(x.get("ctime", 0) or 0) for x in news_list if x.get("ctime")), default=0)
                        if oldest and datetime.fromtimestamp(oldest, tz=BEIJING_TZ) <= target:
                            break
                    if page < max_pages:
                        await asyncio.sleep(self.page_sleep())
            except Exception as e:
                logger.warning(f"[sina] 频道{lid}抓取失败: {e}")
            if items:
                break  # 一个频道就够了

        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        """解析新浪新闻。"""
        try:
            title = raw.get("title", "").strip()
            if not title:
                return None

            item_id = raw.get("docid", str(time.time()))
            intro = raw.get("intro", "").strip()
            url = raw.get("url", "")

            if url and not url.startswith("http"):
                url = f"https://finance.sina.com.cn{url}"

            # 时间
            # v2.7.84 修正：新浪 roll 接口返回的 ctime 是【字符串】，旧代码
            # isinstance(ctime,(int,float)) 判假 → published_at 被设成"抓取时刻"，
            # 导致回溯抓到的历史消息全被当成刚发布（时间过滤失效）。这里先转 int。
            ctime = raw.get("ctime", raw.get("mtime", 0))
            try:
                ctime = int(ctime)
            except (TypeError, ValueError):
                ctime = 0
            if ctime > 0:
                published_at = datetime.fromtimestamp(ctime, tz=BEIJING_TZ)
            else:
                published_at = datetime.now(timezone.utc)

            # 标签
            tags = []
            channel = raw.get("channelid", "")
            if channel:
                tags.append(f"channel:{channel}")
            keywords = raw.get("keywords", "")
            if keywords:
                tags.extend(keywords.split(",")[:3])

            # 重要性由 enricher 统一计算，此处不重复
            return NewsItem(
                source_id=self.source_id,
                source_item_id=str(item_id),
                title=title,
                content=intro if intro else title,
                url=url if url else None,
                published_at=published_at,
                tags=tags,
                importance=0,  # enricher 会重新算
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[sina] parse failed: {e}")
            return None
