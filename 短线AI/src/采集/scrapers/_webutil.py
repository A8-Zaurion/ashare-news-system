"""
网页列表抓取共享工具（v2.10.40 加源专用）。

用途：给「没有 JSON API、只能抓列表页 HTML」的新闻源（中证网/证券日报/统计局等）
提供统一的取页 + 解析小工具，避免每个源各写一遍。

设计原则（左总 2026-10-14："以后你再加，不需要经过我同意，但你要保证 API 不被封"）：
  · 只抓**列表页首屏**（不做深翻页）—— 每个源一轮只发 1 次请求，最不容易触发风控；
  · 用真实 UA + Referer（由 http_client 统一处理）；
  · 解析失败只记日志、返回空，绝不抛异常打断整轮抓取。
"""

import re
from datetime import datetime, timezone, timedelta

from src.工具.http_client import curl_get

BEIJING_TZ = timezone(timedelta(hours=8))

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


async def fetch_html(url: str, timeout: int = 15, referer: str = "") -> str:
    """取列表页 HTML；非 200 或空 → 返回 ""（调用方继续当空处理）。"""
    status, html = await curl_get(url, timeout=timeout, referer=referer or url)
    if status != 200 or not html:
        return ""
    return html


def clean_text(frag: str) -> str:
    """去标签 + 压缩空白。"""
    return _WS_RE.sub(" ", _TAG_RE.sub("", frag or "")).strip()


def date_from_href(href: str, patterns: list[str]) -> tuple[int, int, int] | None:
    """按给定正则列表依次尝试提取 (y, m, d)；失败返回 None。

    patterns 里每个正则需有 3 个捕获组（年、月、日）。
    """
    for p in patterns:
        m = re.search(p, href or "")
        if m:
            try:
                return int(m.group(1)), int(m.group(2)), int(m.group(3))
            except (ValueError, IndexError):
                continue
    return None


def make_dt(y: int, m: int, d: int, hh: int | None = None, mm: int | None = None) -> datetime | None:
    """拼北京时间 datetime。

    hh/mm 缺失时用**当前抓取时刻**的时分兜底 —— 列表页只给日期、不给时刻时，
    这样能让「当天发布」的条目 age≈0 正常入库，而「前一天发布」的条目 age≈24h
    会被盘后 24h 的时间过滤自然挡掉（符合"最新消息"语义）。失败返回 None。
    """
    try:
        now = datetime.now(BEIJING_TZ)
        h = now.hour if hh is None else int(hh)
        mi = now.minute if mm is None else int(mm)
        return datetime(y, m, d, h, mi, tzinfo=BEIJING_TZ)
    except ValueError:
        return None
