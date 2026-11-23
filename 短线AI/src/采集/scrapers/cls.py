"""
财联社电报抓取器 — MD5(SHA1(params)) 签名。
API: https://www.cls.cn/api/cache
"""

import hashlib
import time
from datetime import datetime, timezone, timedelta
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))


def _sign(params: str) -> str:
    """CLS签名: MD5(SHA1(参数字符串))。"""
    sha1 = hashlib.sha1(params.encode()).hexdigest()
    return hashlib.md5(sha1.encode()).hexdigest()


class ClsScraper(BaseScraper):
    """财联社电报 — A股最快消息源。"""

    source_id = "cls"
    source_name = "财联社电报"
    poll_interval_trading = 0        # v2.9.55：盘中**不抓**（盘中消息不进选股窗口）
    poll_interval_after_hours = 600  # v2.9.56：有深翻页兜底了
    timeout = 15
    normal_page_sleep = 0.4          # v2.9.56：财联社常规轮询原值（深翻页时自动放慢到 1.0s）

    async def fetch(self) -> list[dict[str, Any]]:
        """从财联社抓取电报列表。

        v2.7.84：支持深翻页回溯——orchestrator 开机追补时设 `deep_until`（目标时间）
        与 `deep_max_pages`，本方法用游标持续往前翻，直到翻到目标时间
        或达到页数上限。修复"开机晚 → 只抓到最新一屏 → 隔夜窗口没消息 → 选股0票"。
        v2.9.56：深翻页通道换到 /v1/roll/get_roll_list（旧的 /api/cache 只能回溯约
        1.3 小时，见下方注释），常规轮询（未设深翻页）保持旧行为：首屏 + 第二屏（2 页）。
        """
        import asyncio

        items: list[dict[str, Any]] = []
        # 未设 deep_max_pages 时按旧行为翻 2 页（首屏 + 第二屏）
        max_pages = int(getattr(self, "deep_max_pages", 0) or 0) or 2
        target = getattr(self, "deep_until", None)  # 北京时区 datetime 或 None

        # ══════════════════════════════════════════════════════════════
        # v2.9.56 深翻页通道：改用 /v1/roll/get_roll_list（last_time 游标）
        # ──────────────────────────────────────────────────────────────
        # 为什么换接口：旧深翻页走 `/api/cache?name=telegraphList`，但那是"缓存"，
        #   2026-10-02 实测**最深只到约 1.3 小时前**（210 条就翻不动了）→ 开机补不全
        #   隔夜消息，而 cls 是质量最高的源，漏它等于补全白做。
        #   `/v1/roll/get_roll_list` 用 last_time 游标实测可稳定回溯 20 小时+（10 页到位），
        #   字段名（id/title/brief/content/ctime/level/reading_num/subjects）与原
        #   telegraph 完全一致 → parse() 不用改。
        # 只在追补模式（设了 deep_until）启用；常规轮询一字不变。
        # ══════════════════════════════════════════════════════════════
        if target is not None:
            # v2.9.57：`deep_start_ts`（unix 秒）= "从哪开始往前翻"。
            #   默认 None → 从现在开始（**补全/追补的原有行为，一字不变**）。
            #   为什么需要它：本接口只能"从某个时间点往前翻"，所以补 3 个月历史时
            #   若从现在开始，会**把已有的大半年重新翻一遍**（实测多花 2/3 的请求）。
            #   回填脚本会把起点设成"库内该源最早一条"，只翻真正缺的那段。
            last_time = int(getattr(self, "deep_start_ts", 0) or 0) or int(time.time())
            try:
                for _ in range(max(1, max_pages)):
                    params = (f"app=CailianpressWeb&category=&last_time={last_time}"
                              f"&os=web&refresh_type=1&rn=20&sv=7.7.5")
                    url = f"https://www.cls.cn/v1/roll/get_roll_list?{params}&sign={_sign(params)}"
                    data = await curl_get_json(
                        url, timeout=self.timeout, referer="https://www.cls.cn/telegraph/")
                    roll_data = (data.get("data") or {}).get("roll_data") or []
                    if not roll_data:
                        break
                    items.extend(roll_data)

                    oldest = min(
                        (int(x.get("ctime", 0) or 0) for x in roll_data if x.get("ctime")),
                        default=0)
                    if not oldest or oldest == last_time:
                        break
                    # 已翻到目标时间 → 停止
                    if datetime.fromtimestamp(oldest, tz=BEIJING_TZ) <= target:
                        break
                    last_time = oldest
                    await asyncio.sleep(self.page_sleep())
            except Exception as e:
                logger.warning(f"[cls] 深翻页(v1/roll)失败: {e}")
            return items

        # ── 常规轮询（原路径，行为不变）──
        last_time = None
        try:
            for page in range(max_pages):
                if last_time is None:
                    params = "app=CailianpressWeb&name=telegraph&os=web&sv=8.7.9"
                else:
                    params = f"app=CailianpressWeb&lastTime={last_time}&name=telegraphList&os=web&sv=8.7.9"
                url = f"https://www.cls.cn/api/cache?{params}&sign={_sign(params)}"
                data = await curl_get_json(url, timeout=self.timeout, referer="https://www.cls.cn/telegraph/")

                roll_data = data.get("data", {}).get("roll_data", []) or []
                if not roll_data:
                    break
                items.extend(roll_data)

                # v2.7.84 修正：telegraphList 返回【正序】（最旧在前），首屏 telegraph
                # 返回【倒序】——翻页游标必须取本页【最旧】那条的 ctime，否则游标会被
                # 设成"最新时间"，下一页直接空（这就是旧版翻不动、抓不到隔夜消息的原因）。
                oldest_item = min(roll_data, key=lambda x: int(x.get("ctime", 0) or 0))
                new_last = oldest_item.get("ctime")
                if not new_last or new_last == last_time:
                    break
                last_time = new_last

                # 已翻到目标时间（追补模式）→ 停止
                if target is not None:
                    oldest = int(new_last or 0)
                    if oldest and datetime.fromtimestamp(oldest, tz=BEIJING_TZ) <= target:
                        break
                if page < max_pages - 1:
                    await asyncio.sleep(self.page_sleep())
        except Exception as e:
            logger.warning(f"[cls] fetch failed: {e}")

        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        """解析 CLS 电报消息。"""
        try:
            item_id = str(raw.get("id", ""))
            title = raw.get("title", raw.get("brief", ""))
            content = raw.get("content", raw.get("brief", title))
            brief = raw.get("brief", "")

            if not item_id:
                return None

            # 如果 title 为空，用 brief 做标题
            if not title and brief:
                title = brief
            if not title and content:
                title = content[:80]

            # 时间
            ctime = raw.get("ctime", 0)
            if ctime > 0:
                published_at = datetime.fromtimestamp(ctime, tz=BEIJING_TZ)
            else:
                published_at = datetime.now(timezone.utc)

            # 重要性
            level = raw.get("level", "C")
            level_map = {"A": 9, "B": 7, "C": 5}
            importance = level_map.get(str(level), 5)

            reading = raw.get("reading_num", 0)
            if int(reading) > 10000:
                importance = min(importance + 1, 10)

            # 标签
            tags: list[str] = []
            subjects = raw.get("subjects", [])
            if isinstance(subjects, list):
                for sub in subjects:
                    if isinstance(sub, dict):
                        name = sub.get("subject_name", "")
                        if name:
                            tags.append(name)

            # 链接
            url = f"https://www.cls.cn/detail/{item_id}"

            return NewsItem(
                source_id=self.source_id,
                source_item_id=item_id,
                title=str(title or ""),
                content=str(content or ""),
                url=url,
                published_at=published_at,
                tags=tags,
                importance=importance,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[cls] parse failed: {e}")
            return None
