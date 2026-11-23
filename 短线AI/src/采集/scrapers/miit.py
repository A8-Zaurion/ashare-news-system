"""
工业和信息化部抓取器 — 政策解读（官方原发）。

v2.10.42 新增（左总 2026-10-14："争夺一手消息，增加权威性"）：
  · **A 股题材最源头的部委** —— 半导体 / 新能源车 / 电池 / 光伏 / 新材料 / AI / 智能制造
    等赛道的产业政策与规划均出自工信部（实测栏目含《新型电池产业发展"十五五"规划》解读、
    《轻工纺织产业发展"十五五"规划》"一图读懂"等）→ 政策红利第一落点，媒体转载慢半拍。
  · ⚠️ 工信部用**政务云 JPAAS 平台**异步渲染：栏目页本身没有列表，而是一个
      `<script ... url="/api-gateway/jpaas-publish-server/front/page/build/unit" queryData="{…}">`。
    → 解析页面里的 `queryData`（含 webId/tplSetId/pageId 等），再 GET 该接口，
      返回 JSON `{data:{html:"<li>…</li>"}}`。
  · **动态解析 queryData**（不硬编码 pageId）以防官网改版；解析失败只记日志、返回空。
  · 入口：政策解读栏目 `https://www.miit.gov.cn/zwgk/zcjd/index.html`。
  · ⚠️ 只抓首屏（不做深翻页）：最不容易触发风控。
"""

import json
import re
import urllib.parse
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, make_dt, BEIJING_TZ
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_BASE = "https://www.miit.gov.cn"
_PAGE = _BASE + "/zwgk/zcjd/index.html"
_API = _BASE + "/api-gateway/jpaas-publish-server/front/page/build/unit"
_QD_RE = re.compile(r'queryData="([^"]+)"')
_LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
_HREF_RE = re.compile(r'href="([^"]+)"')
_TITLE_RE = re.compile(r'\btitle="([^"]+)"')
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


class MiitScraper(BaseScraper):
    """工信部政策解读。"""

    source_id = "miit"
    source_name = "工信部"
    poll_interval_trading = 0        # 盘中不抓（与其他源一致）
    poll_interval_after_hours = 1800  # 官方源更新慢 → 长间隔
    timeout = 25

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []

        # ① 抓栏目页，提取 JPAAS 片段构建参数（动态，抗改版）
        s0, page = await curl_get(_PAGE, timeout=self.timeout, referer=_BASE + "/")
        if s0 != 200 or not page:
            logger.warning("[miit] 栏目页获取失败")
            return items
        m = _QD_RE.search(page)
        if not m:
            logger.warning("[miit] 未找到 queryData（页面可能改版）")
            return items
        try:
            qd = json.loads(m.group(1).replace("'", '"'))
        except Exception as e:
            logger.warning(f"[miit] queryData 解析失败: {e}")
            return items

        # ② 调 JPAAS 接口拿列表 HTML 片段
        api_url = _API + "?" + urllib.parse.urlencode(qd)
        s1, body = await curl_get(api_url, timeout=self.timeout, referer=_PAGE)
        if s1 != 200 or not body:
            logger.warning("[miit] JPAAS 接口失败")
            return items
        try:
            frag = json.loads(body).get("data", {}).get("html", "")
        except Exception as e:
            logger.warning(f"[miit] 接口 JSON 解析失败: {e}")
            return items

        # ③ 逐 <li> 解析（日期可能被 <font> 包裹，故在块内全文搜索）
        seen: set[str] = set()
        for li in _LI_RE.finditer(frag):
            block = li.group(1)
            hm = _HREF_RE.search(block)
            tm = _TITLE_RE.search(block)
            if not hm or not tm:
                continue
            href, title = hm.group(1), clean_text(tm.group(1))
            dm = _DATE_RE.search(block)
            if len(title) < 6 or href in seen:
                continue
            seen.add(href)
            items.append({
                "href": urllib.parse.urljoin(_BASE, href),
                "title": title,
                "date": dm.group(0) if dm else "",
            })
        logger.info(f"[miit] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title, href, date = raw["title"], raw["href"], raw["date"]
            dm = _DATE_RE.match(date or "")
            published_at = make_dt(int(dm.group(1)), int(dm.group(2)), int(dm.group(3))) if dm else None
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=href,
                title=title[:200],
                content=title[:2000],
                url=href,
                published_at=published_at,
                tags=["miit"],
                importance=0,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[miit] parse failed: {e}")
            return None
