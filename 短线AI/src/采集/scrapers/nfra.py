"""
国家金融监督管理总局（NFRA）抓取器 — "一行一局一会"监管机构收官。

v2.10.43 新增（左总 2026-10-14："争夺一手消息源，增加权威性"）：
  · **银行/保险/信托监管的第一落点**：监管动态 / 政策法规 / 政策解读 / 公告通知 /
    征求意见 / 行政处罚的一手发布（如"《财产保险公司保险产品开发管理规定》"）。
  · ⚠️ 踩坑：官网首页用 AngularJS 前端渲染（`{{x.title}}` 直接躺在 HTML 里），
    静态抓不到列表。真实数据由 `global.getCDN()` 拉**静态 JSON**（CDN 落盘）：
      {origin}/cn/static/data + api.url + "/data_" + 按字母排序的参数串 + ".json"
    实测可用 URL（pageSize 只能是页面用的 7，其它值 404）：
      https://www.nfra.gov.cn/cn/static/data/DocInfo/SelectItemAndDocByItemUUId/data_orderBy=item,pageSize=7.json
    → data[] 为 6 个栏目，每栏目 `docInfoVOList[]`：
        docId / docTitle / publishDate（"2026-10-14 18:02:03"，秒级）
  · 详情 URL：/cn/view/pages/ItemDetail.html?docId={docId}&itemId={itemId}
  · ⚠️ 一轮一次请求（只抓首页 JSON），最不易触发风控。
"""

import json
from datetime import datetime
from typing import Any

from src.采集.scrapers.base import BaseScraper, NewsItem
from src.采集.scrapers._webutil import clean_text, BEIJING_TZ
from src.工具.http_client import curl_get
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ORIGIN = "https://www.nfra.gov.cn"
_JSON_URL = (_ORIGIN + "/cn/static/data/DocInfo/SelectItemAndDocByItemUUId"
             "/data_orderBy=item,pageSize=7.json")
_DETAIL = _ORIGIN + "/cn/view/pages/ItemDetail.html?docId={docId}&itemId={itemId}"


class NfraScraper(BaseScraper):
    """国家金融监督管理总局 — 银行/保险/信托监管一手发布。"""

    source_id = "nfra"
    source_name = "金融监管总局"
    poll_interval_trading = 0
    poll_interval_after_hours = 900   # 监管发布频率低 → 长间隔
    timeout = 15

    async def fetch(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        status, text = await curl_get(_JSON_URL, timeout=self.timeout, referer=_ORIGIN + "/")
        if status != 200 or not text:
            logger.warning(f"[nfra] 接口获取失败 status={status}")
            return items
        try:
            blocks = (json.loads(text).get("data")) or []
        except Exception as e:
            logger.warning(f"[nfra] JSON 解析失败: {e}")
            return items
        seen: set[str] = set()
        for blk in blocks:
            item_id = blk.get("itemId")
            for doc in (blk.get("docInfoVOList") or []):
                doc_id = doc.get("docId")
                title = clean_text(doc.get("docTitle") or "")
                if not doc_id or len(title) < 6 or str(doc_id) in seen:
                    continue
                seen.add(str(doc_id))
                items.append({
                    "title": title,
                    "doc_id": doc_id,
                    "item_id": item_id,
                    "published": doc.get("publishDate") or "",
                    "section": blk.get("itemName") or "",
                })
        logger.info(f"[nfra] 抓取完成: fetched={len(items)}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title = raw["title"]
            url = _DETAIL.format(docId=raw["doc_id"], itemId=raw["item_id"])
            published_at = None
            ts = raw.get("published") or ""
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    published_at = datetime.strptime(ts, fmt).replace(tzinfo=BEIJING_TZ)
                    break
                except ValueError:
                    continue
            if published_at is None:
                published_at = datetime.now(BEIJING_TZ)
            return NewsItem(
                source_id=self.source_id,
                source_item_id=str(raw["doc_id"]),
                title=title[:200],
                content=title[:2000],
                url=url,
                published_at=published_at,
                tags=["nfra"],
                importance=0,
                raw_json={"title": title, "docId": raw["doc_id"],
                          "published": ts, "section": raw.get("section")},
            )
        except Exception as e:
            logger.error(f"[nfra] parse failed: {e}")
            return None
