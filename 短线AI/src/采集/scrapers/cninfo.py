"""
巨潮资讯抓取器 — 官方公告原文。

v2.7.29（2026-08-29）：白名单制过滤——只保留对公司股价可能有影响的公告
（订单/重组/减持/立案/回购注销/业绩预喜等），半年报/章程/担保/说明会/募集资金
等模板噪音在抓取时直接丢弃，不再入库（用户"公司消息只认大订单"+消息源精简）。
"""
import io
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any
from src.采集.scrapers.base import BaseScraper, NewsItem
from src.工具.http_client import curl_post_form
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))

# ── v2.7.29 巨潮白名单（用户定稿：只抓"订单类利好"，订单内掺利空词也排除）──
# 逻辑：先查利空词（有就丢弃，即使标题同时含"中标/合同"），再查订单词（有就保留）

# 利空词（优先级最高：先排除；订单类公告若含这些词同样丢弃）
LIHIT_KW = [
    "立案", "处罚", "退市", "ST", "减持", "警示函", "监管函", "问询", "关注函",
    "质押", "冻结", "解押", "终止", "取消", "撤回", "失败", "违约",
    "立案调查", "行政处罚", "风险提示", "被诉", "仲裁", "担保",
]

# 订单词（利空排除后，命中即保留——订单类利好）
# v2.7.42 扩充真实标题变体："中选/中标候选人/获订单" 等说法不一、但意思都是拿到单子
# v2.7.49 收紧：删"中选/签署"两个宽词（中选=集采降价利空；签署=太宽什么协议都命中）——
#   订单白名单回归"纯硬订单"（用户"巨潮订单级要是纯粹的订单"）：只留 中标/订单/合同/供货/框架协议 等硬单
# v2.7.55 加回"签订/签署"两个动词（用户发现"签订重大合同"类真订单漏抓：中国船舶/逸飞激光等）——
#   噪声（签订募集资金监管协议/签署一致行动协议/金融服务协议）仍由下方 DROP_TEMPLATE/DROP_NONORDER 挡，
#   剩余少量漏网噪声交给 AI 六问（现在有正文了）做语义精筛
KEEP_ORDER = ["中标", "签约", "订单", "大单", "重大合同", "合同", "供货",
              "采购", "销售合同", "合作协议", "预中标", "入围", "框架协议",
              "中标候选人", "获订单", "取得合同", "签订合同", "项目合同",
              "签订", "签署"]

# 沪深两市板块：巨潮 column 参数用 szse(深) / sse(沪)，合并写 "szse,sse" 实测返回0，必须分开查
CNINFO_COLUMNS = ["szse", "sse"]

# 模板噪音（订单词也救不回来的纯模板：章程/说明会/募集资金等）
DROP_TEMPLATE = [
    "股东会", "业绩说明会", "投资者关系", "调研", "接待日",
    "章程", "制度", "募集资金", "现金管理", "委托理财",
    "法律意见书", "法律意见", "核查意见", "审计报告", "持续督导", "保荐机构",
    "分红预案", "利润分配预案", "聘任", "辞任", "离任",
    "召开", "资料", "附件", "会计政策", "修订",
]

# v2.7.42 非订单类协议（搜索词宽泛命中、但不是"拿到订单"的公告——股权/租赁/投资/收购/一致行动等）
# 实测这些词对真订单误伤为0，可安全排除。放在模板排除之后、订单保留之前。
# v2.7.49 扩充：加 集采/带量采购/集中采购/拟中选/中选（集采=降价利空不是订单）、
#   半年度/上半年/经营数据/汇总/情况（定期汇总不是新订单）——订单白名单回归"纯硬订单"
DROP_NONORDER = [
    "一致行动", "股份转让", "股权", "租赁", "合资", "收购", "招商引资", "互不竞争",
    "股份认购", "厂房建设", "资产处置", "土地使用权", "投资协议", "投资意向",
    "投资进展", "控制权", "房屋租赁", "战略合作",
    # 非"新订单"：进展/汇总简报/重审/商标许可（已披露过或非业务拿单）
    "进展公告", "简报", "重新审议", "重审", "注册商标使用许可",
    # v2.7.49：集采（降价利空，不是订单利好）
    "集采", "带量采购", "集中采购", "拟中选", "中选",
    # v2.7.49：定期汇总（半年度/上半年合同汇总=经营数据播报，不是新订单）
    "半年度", "上半年", "经营数据", "汇总", "情况",
]


def _is_keep(title: str) -> bool:
    """用户定稿逻辑：①利空词→丢弃 ②模板词→丢弃 ③非订单协议→丢弃 ④订单词→保留 ⑤其他→丢弃。"""
    # ① 利空优先（订单内掺利空也排除，如"中标后被立案调查"）
    if any(kw in title for kw in LIHIT_KW):
        return False
    # ② 纯模板（订单词救不回来的噪音）
    if any(t in title for t in DROP_TEMPLATE):
        return False
    # ③ 非订单类协议（股权/租赁/投资/收购/一致行动等，v2.7.42）
    if any(t in title for t in DROP_NONORDER):
        return False
    # ④ 订单类利好 → 保留
    if any(kw in title for kw in KEEP_ORDER):
        return True
    # ⑤ 其他（重组/业绩/回购/定增/停牌…）→ 丢弃
    return False


def _download_pdf_content(adjunct_url: str, timeout: int = 20) -> str:
    """下载公告 PDF 并解析正文（v2.7.55）。

    adjunct_url 形如 "finalpage/2026-09-01/1225537136.PDF"，
    完整地址 static.cninfo.com.cn/finalpage/...。失败返回 ""（用标题兜底）。
    """
    if not adjunct_url:
        return ""
    try:
        from pypdf import PdfReader
    except ImportError:
        logger.warning("pypdf 未安装，跳过公告正文下载")
        return ""
    url = f"http://static.cninfo.com.cn/{adjunct_url}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "http://www.cninfo.com.cn/",
    })
    try:
        data = urllib.request.urlopen(req, timeout=timeout).read()
        if not data or data[:4] != b"%PDF":
            return ""
        reader = PdfReader(io.BytesIO(data))
        text = "".join(page.extract_text() or "" for page in reader.pages)
        # 压缩空白，正文太长截断（六问上下文只取前300字，存2000字够用且省库）
        text = " ".join(text.split())
        return text[:2000]
    except Exception as e:
        logger.warning(f"公告正文下载失败 {adjunct_url}: {e}")
        return ""


class CninfoScraper(BaseScraper):
    """巨潮资讯 — 官方公告，权威性最高。"""

    source_id = "cninfo"
    source_name = "巨潮公告"
    poll_interval_trading = 300
    poll_interval_after_hours = 300

    # v2.9.58（2026-10-11）：**只给「历史回填」用**的精简订单词表。
    #   完整 KEEP_ORDER 有 26 个词、大量互为子串（"合同" ⊂ "重大合同"/"销售合同"/"项目合同"…），
    #   回填要按「逐日窗口 × 每词」重复查询，26 词会让请求量爆炸（上万次）。
    #   这 8 个词语义上覆盖绝大多数订单类标题；常规轮询**仍用完整 KEEP_ORDER**，行为不变。
    BACKFILL_KEYWORDS = ["中标", "订单", "合同", "供货", "采购", "签订", "签署", "框架协议"]

    async def fetch(self) -> list[dict[str, Any]]:
        import asyncio

        items: list[dict[str, Any]] = []
        seen: set[str] = set()  # announcementId 去重（同一公告可能被多个订单词/两板块命中）
        target = getattr(self, "deep_until", None)   # v2.9.58：历史回填目标时间（北京时区）或 None
        start_ts = getattr(self, "deep_start_ts", None)   # 库内该源已有段最早时间 → 已有段跳过
        try:
            if target is None:
                # ── 原行为（生产轮询）：最近 3 天，完整词表，单页 ──
                windows = [(datetime.now(BEIJING_TZ) - timedelta(days=3), datetime.now(BEIJING_TZ))]
                keywords = KEEP_ORDER
            else:
                # ── v2.9.58 历史回填：从 target 到此刻，按 7 天分窗（区间太长会超 pageSize 漏数据）──
                windows, cur = [], target
                now_bj = datetime.now(BEIJING_TZ)
                while cur < now_bj:
                    nxt = min(cur + timedelta(days=7), now_bj)
                    windows.append((cur, nxt))
                    cur = nxt + timedelta(seconds=1)
                keywords = self.BACKFILL_KEYWORDS

            for (wf, wt) in windows:
                # v2.9.58：库内已有段（>= start_ts）跳过，避免重翻（补全脚本设的是"库内最早一条"）
                if target is not None and start_ts and wf.timestamp() >= start_ts:
                    continue
                se_date = f"{wf:%Y-%m-%d}~{wt:%Y-%m-%d}"
                for column in CNINFO_COLUMNS:
                    for keyword in keywords:
                        page = 1
                        while page <= 30:            # 单窗口单词翻页取全（每页 30 条）
                            data = await curl_post_form(
                                "http://www.cninfo.com.cn/new/hisAnnouncement/query",
                                data={
                                    "pageNum": str(page), "pageSize": "30",
                                    "column": column, "tabName": "fulltext",
                                    "plate": "", "stock": "", "searchkey": keyword,
                                    "secid": "", "category": "", "trade": "", "seDate": se_date,
                                },
                                timeout=self.timeout,
                                referer="http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
                            )
                            anns = (data.get("announcements") if isinstance(data, dict) else None) or []
                            for a in anns:
                                ann_id = str(a.get("announcementId", ""))
                                if ann_id and ann_id not in seen:
                                    seen.add(ann_id)
                                    a["_type"] = "cninfo"
                                    items.append(a)
                            if len(anns) < 30:
                                break
                            page += 1
                            await asyncio.sleep(0.2)
                        if target is not None:
                            await asyncio.sleep(0.2)   # 回填时放慢，别被风控
        except Exception as e:
            logger.warning(f"[cninfo] fetch failed: {e}")

        # ── v2.7.55：下载公告 PDF 正文（AI 六问要读订单金额/细节，之前 content=title 是空壳）──
        # 去重后一般 7~20 条，每条 PDF ~140KB，同步下载解析几秒到十几秒，抓取周期 300s 不赶时间。
        # v2.9.58：**回填时跳过 PDF 下载**（历史上千条、每条一秒会把回填拖到几十分钟；
        #   而回测只用 tag/档位/时间，正文非必需）→ 回填的公告 content 用标题兜底。
        if items and target is None:
            import asyncio
            loop = asyncio.get_event_loop()
            for a in items:
                adjunct = a.get("adjunctUrl", "") or ""
                if adjunct:
                    try:
                        content = await loop.run_in_executor(None, _download_pdf_content, adjunct)
                        if content:
                            a["_content"] = content
                    except Exception as e:
                        logger.warning(f"正文下载异常 {adjunct}: {e}")
        return items

    def parse(self, raw: dict[str, Any]) -> NewsItem | None:
        try:
            title = raw.get("announcementTitle", "")
            code = raw.get("secCode", "")
            name = raw.get("secName", "")
            ann_id = str(raw.get("announcementId", ""))
            ann_time = raw.get("announcementTime", 0)

            if not title or not code:
                return None

            # v2.7.29：白名单制过滤——只留"订单类利好"（利空词先排除，订单内掺利空也丢弃）
            if not _is_keep(title):
                return None

            # 保留的只剩订单类利好（利空全被 _is_keep 排除）
            importance = 8

            published_at = datetime.fromtimestamp(ann_time / 1000, tz=BEIJING_TZ) if ann_time > 0 else datetime.now(BEIJING_TZ)

            # v2.7.55：content 用下载的 PDF 正文（AI 六问要读订单金额/细节），失败兜底用标题
            content = raw.get("_content", "") or title

            return NewsItem(
                source_id=self.source_id,
                source_item_id=ann_id,
                title=f"{name}({code}) {title[:60]}",
                content=content,
                url=f"http://www.cninfo.com.cn/new/disclosure/detail?announcementId={ann_id}",
                published_at=published_at,
                tags=["公告", f"stock:{code}"],
                importance=importance,
                raw_json=raw,
            )
        except Exception as e:
            logger.error(f"[cninfo] parse failed: {e}")
            return None
