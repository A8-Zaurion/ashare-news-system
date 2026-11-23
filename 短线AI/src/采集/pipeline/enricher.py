"""
消息增强器 — 提取标签、股票代码、板块、重要性评分。

v2.7.30：平庸消息硬拦截——命中平庸词（年报/回购/担保/收评/汇率常态等）且无强信号
（降息/涨价/中标/立案等）→ 返回 None 丢弃，不入库/不进AI/不进候选池（用户"信息更少、更好"）。
"""

from src.采集.scrapers.base import NewsItem
from src.工具.text import (
    extract_stock_codes, extract_sectors, compute_importance, classify_news,
)
from src.工具.boring import is_boring


def enrich(item: NewsItem) -> NewsItem | None:
    """增强 NewsItem：标签、评分、分类。平庸消息返回 None。"""
    full_text = item.title + " " + (item.content or "")

    # ── v2.7.30 平庸消息硬拦截（cninfo 已在抓取层白名单，主要挡 cls/sina）──
    if is_boring(item.title, item.content or ""):
        return None

    # 新闻分类
    category = classify_news(item.title, item.content)
    item.tags.append(f"cat:{category}")

    # 提取股票代码（公司名匹配 + 正则兜底）
    # v2.7.63：cninfo（巨潮公告）只从标题提主体公司——标题固定"公司名(代码) 关于XXX的公告"，
    # 主体公司明确；正文里提到的合同对手方/审计机构/关联方不是受益公司，全文匹配会打错 stock 标签
    # （v2.7.55 抓正文后正文含大量公司名，导致 D 档 code/title 错位、真订单股被淹没）。
    # cls/sina 保持"标题+正文"全文匹配（要识别消息里所有相关公司）。
    stock_text = item.title if getattr(item, "source_id", "") == "cninfo" else full_text
    codes = extract_stock_codes(stock_text)  # 旧版正则
    try:
        from src.工具.stock_names import extract_stock_codes_from_text
        name_codes = extract_stock_codes_from_text(stock_text)
        codes = list(dict.fromkeys(name_codes + codes))  # 合并去重，公司名优先
    except Exception:
        pass
    if codes:
        item.tags.extend([f"stock:{c}" for c in codes])

    # 提取板块
    sectors = extract_sectors(full_text)
    if sectors:
        item.tags.extend([f"sector:{s}" for s in sectors])

    # 重要性评分
    if item.importance == 0:  # 抓取器没设分，用统一算法
        item.importance = compute_importance(item.title, item.content)

    # 去重标签
    item.tags = list(dict.fromkeys(item.tags))

    return item
