"""
抓取器抽象基类 — 所有数据源抓取器必须继承此类。

每个抓取器只需实现 fetch() 和 parse() 两个方法。
使用 curl 子进程绕过代理，直接连接数据源。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from typing import Any

from src.工具.http_client import curl_get_json, curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))


# ═══════════════════════════════════════════════════════════════
# 统一消息数据结构
# ═══════════════════════════════════════════════════════════════

@dataclass
class NewsItem:
    """所有数据源归一化后的统一消息结构。"""

    source_id: str              # 来源标识: "cls", "sina", "jin10", ...
    source_item_id: str         # 原始消息ID
    title: str                  # 标题
    content: str = ""           # 正文
    url: str | None = None      # 原文链接
    published_at: datetime | None = None
    tags: list[str] = field(default_factory=list)
    importance: int = 5          # 重要性 0-10
    simhash: int = 0             # SimHash 指纹 (由 dedup 设置)
    raw_json: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ═══════════════════════════════════════════════════════════════
# 抽象基类
# ═══════════════════════════════════════════════════════════════

class BaseScraper(ABC):
    """抓取器抽象基类 — 使用 curl 直连绕过代理。"""

    source_id: str = ""
    source_name: str = ""
    poll_interval_trading: int = 60
    poll_interval_after_hours: int = 300
    max_retries: int = 3
    timeout: int = 15
    referer: str = ""

    # v2.9.56：翻页"页间等待"。深翻页（设了 deep_until）时放慢到 1.0s，
    #   让补全看起来像"人工一页页往下翻"（约 1 页/秒），而不是机器连点。
    #   常规轮询沿用各自原来的值（sina/东财/见闻 0.3、同花顺 0.5、cls 0.4）。
    normal_page_sleep: float = 0.3
    deep_page_sleep: float = 1.0

    # v2.9.57：**只给「历史消息回填」用**的时间上限（秒）。None = 用常规时间过滤
    #   （盘中/盘后/追补三档）。回填脚本会临时设成几天 —— 否则 normalize 里
    #   "追补只收 48 小时"的上限，会把辛苦挖回来的历史消息全部丢掉。
    backfill_max_age: int | None = None

    # v2.9.57：**只给「历史消息回填」用**的翻页起点（unix 秒）。None = 从现在开始。
    #   接口只能"从某时间点往前翻"，不设它 → 补 3 个月历史要先把已有的大半年重翻一遍
    #   （实测多花 2/3 的请求）。目前仅 cls 的深翻页通道读它；其余源忽略。
    deep_start_ts: int | None = None

    def page_sleep(self) -> float:
        """当前模式下每翻一页要等的秒数（深翻页 → 更慢）。"""
        return self.deep_page_sleep if getattr(self, "deep_until", None) is not None \
            else self.normal_page_sleep

    @abstractmethod
    async def fetch(self) -> list[dict[str, Any]]:
        """从数据源抓取原始数据列表。"""
        ...

    @abstractmethod
    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        """将一条原始数据解析为 NewsItem，失败返回 None。"""
        ...

    # ── 模板方法 ──

    async def run(self) -> list[NewsItem]:
        """执行一次完整抓取周期: fetch → parse。"""
        raw_items = await self.fetch()
        results: list[NewsItem] = []

        for raw in raw_items:
            try:
                item = self.parse(raw)
                if item is not None:
                    results.append(item)
            except Exception:
                logger.warning(
                    f"[{self.source_id}] 解析消息失败",
                    raw_keys=list(raw.keys())[:5],
                    exc_info=True,
                )

        logger.info(
            f"[{self.source_id}] 抓取完成: fetched={len(raw_items)} parsed={len(results)}"
        )
        return results
