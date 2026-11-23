"""
共享选股评分引擎 — 浏览器看板和微信推送使用完全相同的评分逻辑。
确保一致性：同一只股票在微信和看板上是同一个档次。
"""

import re
from datetime import datetime, timezone, timedelta
from src.工具.logging_config import get_logger
from src.工具.trading_window import resolve_after

logger = get_logger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))

# ── 与 stats.py 的 recommendations 完全一致的常量 ──
EXCLUDE = {"跌停", "暴跌", "崩盘", "减持", "处罚", "立案", "退市", "亏损",
           "闪崩", "ST", "终止上市", "净卖出", "问询", "监管函", "警示函",
           # 风险/异常/利空——绝对不能推
           "风险提示", "异常波动", "交易异常", "停牌核查", "关注函",
           "通报批评", "公开谴责", "责令改正", "立案调查",
           "冻结", "强制平仓", "被动减持", "退市风险", "破产",
           "违约", "诉讼", "仲裁", "债务逾期", "商誉减值",
           "业绩下滑", "预亏", "同比下降", "大幅下降",
           "留置", "轮候冻结", "司法划转", "披星戴帽", "重整申请",
           # 市场评论——不是个股催化剂，不应产生交易信号
           "收评", "午评", "早评", "解盘", "盘前必读", "盘后总结",
           # 异动描述——已经涨/跌完了，不是催化剂
           "异动", "拉升", "急拉", "直线拉升", "快速拉升",
           "涨停板", "跌停板", "封板", "炸板", "冲高回落"}
# v2.7.60：BOOST 利好词表已删（关键词判断利好退役，利好交 AI 六问）

PRE_SKIP = ["季度报告", "年度报告", "半年报", "年报摘要",
            "董事会", "监事会", "股东大会", "信息披露", "公司章程",
            "募集资金", "闲置募集", "现金管理", "委托理财",
            "提供担保", "担保额度", "对外担保", "关联交易",
            "计提减值", "资产减值", "人事变动", "更正公告", "补充公告",
            "审计报告", "法律意见书", "独立财务顾问", "承诺函",
            "证券代码", "公告编号", "本公司及董事会", "误导性陈述",
            "释义", "重要内容提示", "会计政策", "管理制度",
            # 市场评论/总结类——无个股催化剂，不产生交易信号
            "收评", "午评", "早评", "盘前必读",
            "日报", "周报", "月报", "晨报", "晚报",
            "解盘", "盘面", "收盘", "收市", "盘口",
            "涨跌幅", "成交额", "资金流向", "机构调研"]

SUBSTANCE_KW = ["签订", "签署", "合同", "中标", "突破", "获批", "合作", "协议", "订单",
                "涨价", "增持", "回购", "分红", "预喜", "超预期",
                "政策", "国务院", "发改委", "央行", "降息", "降准",
                "首次", "量产", "商用", "私有化", "控制权", "重大合同",
                "重组", "借壳", "暴涨", "跳涨", "创纪录", "历史新高",
                "突发", "重磅", "紧急", "独家", "新能源补贴", "芯片扶持",
                "产业基金", "专项债", "新基建", "减税", "重大突破",
                "LPR", "MLF", "印花税", "IPO暂停", "金融委"]

# ── v2.7.29：公司消息"大订单"白名单（用户：对公司只看订单，而且是大订单）──
# 公司自己发的消息只有命中"业务订单类"才参与选股；
# 回购/增持/担保/章程/说明会/减持/业绩发布等一律不参与
# （减持/立案等利空由 NEG_PRE 排除）
BIG_ORDER_KW = ["中标", "签约", "订单", "大单", "重大合同", "合同",
                "签署", "供货", "采购", "销售合同", "合作协议",
                "预中标", "入围", "框架协议"]

# v2.7.60：LANDING_EXCLUDE（并购/重组/定增/正式公告）已删——落地是利好还是利空交 AI 判断

NEG_PRE = ["减持", "处罚", "立案", "退市", "亏损", "暴雷", "闪崩",
           "净卖出", "问询", "监管函", "警示函", "监管措施", "行政监管",
           "处罚决定", "通报批评", "公开谴责", "责令改正", "立案调查",
           "冻结", "强制平仓", "被动减持", "终止上市", "退市风险", "破产",
           # v2.7.59 第一步：补无歧义硬利空词（质押/商誉减值/预亏/业绩大幅下滑）
           "质押", "商誉减值", "预亏", "业绩预亏", "大幅下降", "业绩下滑",
           "债务逾期", "违约", "诉讼", "仲裁", "重整申请", "披星戴帽"]

_VALID_STOCK = re.compile(r'^(60\d{4}|00\d{4})$')


# v2.7.60：EARNINGS_LANDING（业绩公布=靴子落地）已删——业绩超预期/不及预期交 AI 判断
# v2.7.60：ACTIVE_SECTORS（活跃板块加分）已删——板块是否活跃交 AI/传导判断


def score_and_grade(stock_info: dict, code: str) -> tuple[int, str]:
    """关键词打分已整体退役（v2.7.60）。

    现在只做两件事：
    1. 利空关键词一票否决（NEG_PRE / 硬利空）→ C 档淘汰
    2. 纯 cninfo 无实质公告 → C 档淘汰

    利好判断 + S/A/B 分档 100% 交给 AI 六问（ai_penetration 输出 grade）。
    非利空候选统一返回中性占位档 "B"（最终档位由 AI 六问覆盖）。
    （v2.7.79 已删 D 巨潮订单档，纯 cninfo 订单股并入 B 档走正常流程）

    返回: (score, grade)  grade ∈ {"B","C"}（S/A 由 AI 六问定）
    """
    # 排除硬利空（标题+正文全文判断，一票否决）
    titles = stock_info.get("titles", [])
    all_titles = " ".join([t["text"] if isinstance(t, dict) else t for t in titles])
    contents = stock_info.get("contents", [])
    all_text = all_titles + " " + " ".join(contents)
    if any(kw in all_text for kw in NEG_PRE):
        return (0, "C")

    # 纯cninfo+无实质利好 → 跳过（进 B 档前先查 cninfo 是否有实质）
    # v2.7.65：只用标题判断实质（cninfo 正文是 PDF 模板措辞——董事会/监事会/证券代码/关联交易，
    # 全文匹配会把真订单股误判成"模板公告"打成 C 档；v2.7.55 抓正文后此 bug 暴露）。
    # 实质看标题（"关于签署XXX合同的公告"），cninfo 抓取层已白名单过滤只留订单类。
    non_cninfo = [s for s in stock_info.get("sources", set()) if s != "cninfo"]
    if not non_cninfo:
        skip_hits = [kw for kw in PRE_SKIP if kw in all_titles]
        has_substance_cninfo = any(kw in all_titles for kw in SUBSTANCE_KW)
        if len(skip_hits) >= 2 or not has_substance_cninfo:
            return (0, "C")

    # ── 非利空候选：中性占位档 B，最终 S/A/B 由 AI 六问定 ──
    # （v2.7.79 已删 D 巨潮订单档——纯 cninfo 订单股并入 B 档走正常流程）
    return (50, "B")


# v2.10.59（2026-10-17 清理）：`tier_emoji()` / `tier_label()` 已删除 ——
#   档位制度取消（v2.10.37）后**全项目零调用**，纯死代码。


async def get_picks(hours: int = 12, limit: int = 120, before: datetime | None = None) -> list[dict]:
    """获取选股分级推荐 — 看板和推送统一数据源。

    v2.6.9 扩池：按档位配额选取（S前30 / A前40 / B前50），保证 S/A/B 都有票，
    不再按总分一刀切只留高分（否则 B 级 115 只全被截断，池子假性倒挂）。

    返回: [{"code", "name", "score", "grade", "sources": [...], "titles": [...], "is_policy": bool}, ...]
    """
    from src.存储.database import get_sessionmaker
    from src.存储 import repository as repo

    sm = get_sessionmaker()
    async with sm() as session:
        items = await repo.list_news(
            session,
            # v2.7.90：published_at 为北京时间(naive)，窗口须按北京时间算（原 UTC 写法多放宽 8 小时）
            # v2.9.12：改用【精确窗口起点】——原 "now - timedelta(hours=hours)" 里的 hours
            # 是 ceil 向上取整，会把起点提前最多 59 分钟，放进"当天已反应过"的过时消息
            # （2026-09-21 实测：本应从周五15:00起，实际从14:01起，多含5条且都被AI挑中）。
            after=resolve_after(hours),
            before=before,
            limit=3000,
        )

    stock_info: dict[str, dict] = {}

    # ── v2.7.63：板块传导（规则查成分股表）已整体删除 ──
    # 用户决策："不需要规则查成分股表，AI没想到，说明人类也想不到"
    # "政策→板块→个股"改由 AI 深读（discover_beneficiaries）直接推断受益股，
    # 不再用申万行业成分股表空降整个板块进候选（噪声大、粒度粗）。
    # sector_bonus / sector_stocks / policy_sectors 已随传导一起删除。

    # ══════════════════════════════════════════════════════════════
    # v2.9.32：路1「消息 → 个股直连」正式下线（左总 2026-09-22 定案）
    # ──────────────────────────────────────────────────────────────
    # 左总原话："发现消息直接传导至股票的胜率很低、盈亏比很小，所以把
    # 消息直接传导至股票这规则去掉。"
    # 数据佐证（回测/回测_消息时间段口径.py + 回测_点名个股错误率.py）：
    #   隔夜"标题点名个股"消息 5,981 条里，真正前瞻驱动只有 8.9%；
    #   例行公告/财报 46.3%、行业综述 44.8%、涨停结果类 10%；
    #   "机器人"(300024) 这类行业通用词被误命中 133 次，
    #   "江苏日久光电股份有限公司"还会误命中"光电股份"(600184)。
    # → 候选池只保留【唯一路径】：消息 → 受益链 → 板块 → AI挑个股
    #   （在 ai_penetration._merge_sector_candidates 里完成）。
    # ⚠️ 回滚：把 _DIRECT_ROUTE 改回 True 即恢复旧行为（下面整段路1 代码原样保留）。
    # ══════════════════════════════════════════════════════════════
    _DIRECT_ROUTE = False

    for item in (items if _DIRECT_ROUTE else []):
        title = item.title or ""
        content = item.content or ""
        full = title + content
        has_exclude = any(kw in full for kw in EXCLUDE)

        # ── v2.7.29：公司消息只认大订单（用户"对公司只看订单，而且是大订单"）──
        # 公司自己发的消息（cat:公司：回购/担保/章程/说明会/减持等）若无大订单词 →
        # 该消息提及的股票不进候选池；政策/行业/外盘消息不受影响。
        # （源头 cninfo 已白名单过滤，这里是第二道保险，覆盖 cls/sina 里的公司小消息）
        _tags = item.tags or []
        if any(t == "cat:公司" for t in _tags):
            _big_order = any(kw in full for kw in BIG_ORDER_KW)
            if not _big_order:
                continue  # 公司小消息，跳过（其股票不进候选池）

        codes = set()
        for tag in item.tags:
            if tag.startswith("stock:"):
                c = tag[6:]
                if _VALID_STOCK.match(c) and not c.startswith('688'):
                    codes.add(c)
        found = [c for c in _VALID_STOCK.findall(full) if not c.startswith('688')]
        codes.update(found)

        for code in codes:
            if has_exclude:
                continue
            if code.startswith("8") or code.startswith("4"):
                continue
            if code not in stock_info:
                stock_info[code] = {
                    "mentions": 0, "sources": set(), "source_urls": {}, "titles": [],
                    "contents": [],  # 正文内容（六问/力度/评分都用全文，不只标题）
                    "is_policy": False, "positive_hits": 0, "imp_total": 0,
                    "tier_s_count": 0, "tier_a_count": 0,
                    "sectors": set(),
                }
            info = stock_info[code]
            info["mentions"] += 1
            info["sources"].add(item.source_id)
            if item.source_id not in info["source_urls"] and item.url:
                info["source_urls"][item.source_id] = item.url
            info["imp_total"] += item.importance or 5
            # 收集正文（最多3条，每条400字符；聚合消息的受益细节都在正文里）
            if len(info["contents"]) < 3 and content:
                info["contents"].append(content[:400])
            # v2.7.59 第一步：删 BOOST 利好词加分（关键词判断利好，改用 AI 语义判断）
            if any(t == "cat:政策" for t in item.tags):
                info["is_policy"] = True
            # 收集板块关联
            for tag in (item.tags or []):
                if tag.startswith("sector:"):
                    info["sectors"].add(tag[7:])
            # 统计S/A级消息提及次数（政策/产业级消息权重远高于公司公告）
            item_tier = getattr(item, 'tier', None) or ''
            if item_tier == 'S':
                info["tier_s_count"] += 1
            elif item_tier == 'A':
                info["tier_a_count"] += 1
            if len(info["titles"]) < 5:
                info["titles"].append({"text": title[:80], "url": item.url or "", "source": item.source_id})

    # ── v2.7.63：板块传导扩池已删（不再查成分股表空降整板块）──
    # v2.9.32：路1「消息直接点名股票」已下线（见上方 _DIRECT_ROUTE 注释）——
    # 候选池现在【唯一】来自 ai_penetration 的「消息→受益链→板块→AI挑个股」。

    # 评分 + 分级
    scored = []
    for code, info in stock_info.items():
        src_count = len(info.get("sources", set()))
        mentions = info.get("mentions", 1)
        title_dicts = info.get("titles", [])
        title_texts = [t["text"] if isinstance(t, dict) else str(t) for t in title_dicts]
        all_titles = " ".join(title_texts)

        # 过滤器（与stats.py一致，但放宽：单源低提及不再硬淘汰，交给P7把关）
        if src_count < 1 and mentions < 1:
            continue
        if "解禁" in all_titles:
            continue
        if title_texts and all("龙虎榜" in t for t in title_texts):
            continue
        if len(title_texts) >= 2 and len(set(title_texts)) == 1:
            continue

        score, grade = score_and_grade(info, code)
        # C级直接跳过，不推荐
        if grade == "C":
            continue
        # v2.7.70：消息性质分级（与消息看板 news_tier 同源）——政策→S / 行业→A / 其他→B
        # 股票档位按"它命中的最高消息级别"定，而不是 AI 打的分。AI 分数只用于档内排序+淘汰。
        if info.get("is_policy") or info.get("tier_s_count", 0) > 0:
            msg_tier = "S"
        elif info.get("tier_a_count", 0) > 0:
            msg_tier = "A"
        else:
            msg_tier = "B"
        # 去重标题（按文本前30字去重，保留URL信息）
        seen = set()
        deduped_titles = []
        deduped_links = []
        for t in title_dicts:
            tt = t["text"] if isinstance(t, dict) else str(t)
            tu = t.get("url", "") if isinstance(t, dict) else ""
            if tt[:30] not in seen:
                seen.add(tt[:30])
                deduped_titles.append(tt)  # 字符串格式，兼容推送端
                deduped_links.append({"text": tt, "url": tu})  # 带URL，供看板
        scored.append({
            "code": code,
            "score": score,
            "grade": grade,
            "sources": sorted(info["sources"]),
            "source_urls": info.get("source_urls", {}),
            "titles": deduped_titles[:3],
            "contents": info.get("contents", [])[:2],  # 正文（六问/力度用）
            "title_links": deduped_links[:5],
            "is_policy": info.get("is_policy", False),
            "msg_tier": msg_tier,  # v2.7.70：消息性质（S政策/A行业/B其他）
            "mentions": info["mentions"],
        })

    scored.sort(key=lambda x: x["score"], reverse=True)

    # ── v2.7.51：新股硬拦（打新红利不算选股能力）──
    # 用户"把打新股去了，不要打新股"：N长鑫+465% / 嘉立创+146% / 马矿+290% 全是
    # 上市首日/次日无涨跌幅限制暴涨被算 win（AI 已识别"新股无历史"但被 S 级豁免留下）。
    # 上市不满60天的新股踢出候选（覆盖注册制前5日无涨跌幅限制+首月筹码不稳定期）。
    # 放在排序后、配额取票前：新股不占 S/A/B 配额，后面的票自动补上。
    from src.工具.listing_date import filter_new_stocks
    _before_new = len(scored)
    scored = await filter_new_stocks(scored)
    if len(scored) < _before_new:
        logger.info(f"新股剔除 {_before_new - len(scored)} 只（上市不满60天，打新红利不算选股能力）")

    # ── 查名称/价格/市值/换手（先查价，传导股弹性排序要用）──
    from src.工具.price_check import check_prices
    codes = [s["code"] for s in scored]
    prices = await check_prices(codes) if codes else {}

    for s in scored:
        pinfo = prices.get(s["code"], {})
        s["name"] = pinfo.get("name", "")
        s["price"] = pinfo.get("price", 0)
        s["pct"] = pinfo.get("pct", 0)
        s["prev_close"] = pinfo.get("prev_close", 0)
        s["cap"] = pinfo.get("circulating_market_cap", 0)  # 流通市值(亿)

    # ── v2.7.63：传导股排序/配额已删（板块传导整条链路已删，无传导股）──

    # ── v2.7.70 恢复广撒网：候选全量进 AI 打分 ──
    # 关键词打分退役后，所有非利空、非 D 候选都是 B 占位（S/A 由 AI 打分后才定），
    # 所以这里 B 配额 = 候选总量上限。放宽到 120（对齐 limit），保证候选全进 AI 打分，
    # 不因"B 配额 50"把候选截断（票量恢复的关键）。
    _QUOTA = {"S": 30, "A": 40, "B": 120}
    _slot = []
    for _g in ("S", "A", "B"):
        _pool = [s for s in scored if s["grade"] == _g]
        _slot.extend(_pool[:_QUOTA.get(_g, 30)])
    _slot.sort(key=lambda x: x["score"], reverse=True)
    if limit > 0:
        _slot = _slot[:limit]
    scored = _slot

    # 过滤掉C级，按分数重排
    scored = [s for s in scored if s["grade"] != "C"]
    scored.sort(key=lambda x: x["score"], reverse=True)

    return scored[:limit]


# ═══════════════════════════════════════════════════════════════
# 单点穿透验证 — 与 stats.py 完全一致的逻辑
# ═══════════════════════════════════════════════════════════════

NEGATIVE_KW = ["跌停", "暴跌", "崩盘", "减持", "处罚", "立案", "退市", "亏损",
               "暴雷", "闪崩", "ST", "净卖出", "问询", "监管函", "警示函",
               "跌超", "停牌", "违约", "诉讼", "仲裁", "债务逾期", "商誉减值",
               "业绩下滑", "预亏", "同比下降", "大幅下降",
               "监管措施", "行政监管", "处罚决定", "警示", "问询函",
               "通报批评", "公开谴责", "责令改正", "立案调查", "留置",
               "冻结", "轮候冻结", "司法划转", "强制平仓", "被动减持",
               "终止上市", "披星戴帽", "退市风险", "破产", "重整申请"]

# v2.7.69：以下词表（STALE_SIGNAL/ADMIN_STALE/PREVIEW_SIGNAL/LANDING_SIGNAL/
# STRONG_TITLE/TEMPLATE_KW）随 _verify_stock 一起删除——它们只被那个死函数使用。
# 落地性/过时判断已由消息精读层（landing 字段）承接，定档由 AI 六问承接。


def _has_negative(news_items: list, code: str) -> bool:
    """v2.7.60：利空硬拦第二道保险——查该股当天是否被硬利空消息点名（NEGATIVE_KW）。

    关键词打分退役后，这是唯一保留的关键词判断（利空一票否决）。
    返回 True = 有利空，淘汰。
    """
    for item in news_items:
        title = item.title or ""
        content_text = item.content or ""
        full = title + content_text
        if code not in full and not any(tag == f"stock:{code}" for tag in (item.tags or [])):
            continue
        if any(kw in full for kw in NEGATIVE_KW):
            return True
    return False


# v2.7.69：_verify_stock（旧的关键词单点穿透验证：查利空→判新旧→挖深度）已删——
# 该函数在 v2.7.60 关键词打分退役后已成死代码（无调用点），
# 其职责（利空淘汰→score_and_grade 的 NEG_PRE、落地性/过时→消息精读层、定档→AI六问）已由新链路承接。


async def get_picks_verified(hours: int = 12, limit: int = 120, before: datetime | None = None) -> list[dict]:
    """获取经单点穿透验证的SAB推荐 — 看板和推送的唯一数据源。

    看板API和微信推送都调用此函数，确保完全一致。
    v2.6.9 扩池：候选 limit 50→120，AI 穿透前按档配额（S全留/A前40/B前40），
    AI 分批审核后最终推送数量大幅增加（S/A/B 都更多）。
    """
    # 先拿到基础评分
    picks = await get_picks(hours=hours, limit=120, before=before)

    # v2.9.32：路1 下线后 picks 恒为空 —— 这里**不能**因为空就返回，
    # 否则「消息→受益链→板块→AI挑股」这条路2 根本不会执行（候选池由 ai_penetration 内部填充）。
    if not picks:
        logger.info("候选池为空（路1 已下线），继续走板块传导路2")

    # 获取原始消息列表用于验证
    from src.存储.database import get_sessionmaker
    from src.存储 import repository as repo
    sm = get_sessionmaker()
    async with sm() as session:
        news_items = await repo.list_news(
            session,
            # v2.7.90：published_at 为北京时间(naive)，窗口须按北京时间算（原 UTC 写法多放宽 8 小时）
            # v2.9.12：改用【精确窗口起点】——原 "now - timedelta(hours=hours)" 里的 hours
            # 是 ceil 向上取整，会把起点提前最多 59 分钟，放进"当天已反应过"的过时消息
            # （2026-09-21 实测：本应从周五15:00起，实际从14:01起，多含5条且都被AI挑中）。
            after=resolve_after(hours),
            before=before,
            limit=3000,
        )

    # ── v2.7.60：关键词打分退役，逐只只做"利空硬拦"（其余交给 AI 六问）──
    verified = []
    for p in picks:
        code = p["code"]
        is_policy = p.get("is_policy", False)

        # 利空关键词预检（一票否决，唯一保留的关键词判断）
        all_titles = " ".join(p.get("titles", []))
        if any(kw in all_titles for kw in NEG_PRE):
            continue

        # 第二道利空保险：NEGATIVE_KW（覆盖更全的硬利空词）
        if _has_negative(news_items, code):
            continue

        # D 档（纯 cninfo 订单股）已在 score_and_grade 识别，这里原样保留
        p["warnings"] = []
        verified.append(p)

    # ── 候选全量进 AI 六问（不再按关键词档位配额，S/A/B 由 AI 六问定）──
    # 上限靠 ai_penetration 的分批机制（每批20×4=80只）自然收敛
    verified.sort(key=lambda x: x.get("score", 0), reverse=True)

    # ── AI单点穿透六问（手册第五步）──
    from src.分析.核心.ai_penetration import ai_penetration
    ai_result, ai_ok = await ai_penetration(verified, news_items, hours=hours)

    if not ai_result and ai_ok:
        # AI 正常完成但全淘汰 → 诚实空仓（不推垃圾，宁缺毋滥）
        logger.info("AI全淘汰，今日无推荐（诚实空仓）")
        return []

    # ══════════════════════════════════════════════════════════════
    # v2.9.34（2026-09-22 左总"治标"）：给缺 cap 的候选补查流通市值
    # ──────────────────────────────────────────────────────────────
    # 实盘 bug（2026-09-22）：`cap_ok()` 对 cap<=0 一律放行，而
    # `ai_penetration._merge_sector_candidates` 追加的【板块传导候选】从不写 cap 字段，
    # 上面的查价又只针对路1 的 scored（v2.9.32 删路1 后恒为空）
    # → 传导票 cap=0 → **市值过滤(20-100亿) 100% 失效**，
    #   当天推出长电科技(1293亿)/华天科技(609亿)/通富微电(975亿) 三只千亿股。
    # 这里补上，让后面的市值过滤真正生效（治本在 _ai_pick_sector_stocks 里先筛名单）。
    # ⚠️ 查不到市值仍保持 0 → cap_ok 放行（不因取数失败误杀）。
    # ══════════════════════════════════════════════════════════════
    _missing_cap = [p["code"] for p in ai_result if not p.get("cap")]
    if _missing_cap:
        try:
            from src.工具.price_check import check_prices as _check_prices
            _px_map: dict[str, dict] = {}
            _CHUNK = 60
            for _i in range(0, len(_missing_cap), _CHUNK):
                _px_map.update(await _check_prices(_missing_cap[_i:_i + _CHUNK]) or {})
            _filled = 0
            for p in ai_result:
                if p.get("cap"):
                    continue
                _info = _px_map.get(p["code"]) or {}
                _cap = float(_info.get("circulating_market_cap") or 0)
                if _cap > 0:
                    p["cap"] = _cap
                    _filled += 1
                if not p.get("name"):
                    p["name"] = _info.get("name", "") or p.get("name", "")
                # 顺带补价格/昨收（模拟盘与看板要用）
                for _k, _src in (("price", "price"), ("prev_close", "prev_close")):
                    if not p.get(_k) and _info.get(_src):
                        p[_k] = _info[_src]
            logger.info(f"传导候选补市值: {_filled}/{len(_missing_cap)} 只"
                        f"（v2.9.34 修复市值过滤失效；其余取数失败保持放行）")
        except Exception as _e:
            logger.warning(f"补市值失败，市值过滤可能失效: {type(_e).__name__} {_e}")

    if not ai_result:
        # AI 技术性失败 → 空仓（用户"AI六问不会失败"，真失败也不拿关键词硬凑）
        logger.info("AI穿透技术失败，今日无推荐（宁缺毋滥）")
        return []

    # ── v2.7.98：胜率最大化 —— 档位过滤（主体只推 S/A，B 档仅作保底）──
    # 数据依据（历史战绩全样本 510 笔，2026-09-17 实测）：
    #   S 档  87笔  当天52.9%  滚动3天72.6%  均涨 **+5.66%**  第3天57.1%
    #   A 档 111笔  当天52.3%  滚动3天63.1%  均涨 **+4.84%**  第3天48.6%
    #   B 档 311笔  当天54.0%  滚动3天59.5%  均涨 **+0.92%**  第3天37.0%
    # → B 档"当天胜率"与 S/A 持平，但**均涨只有 S 的 1/6、第3天胜率 37% vs 57%**：
    #   涨不动且拿不住，撒 B 档的网是稀释收益而非摊薄风险。
    # 左总定调"票少板块少都没事，要胜率高+涨幅大" → 主体只留 S/A；
    # ⚠️ v2.10.21（2026-10-08）**更新**：左总"微信推送要抄看板上的" → 保留档位改由**配置**决定
    #    （`选股策略.yaml → 档位.保留档位`），当前为 `[S,A,B]` ⇒ 推送 = 看板链路（含 B 档）。
    #    下一条 v2.9.43「只留 S/A」的决定被本次覆盖；模拟盘仍只买 [A,S]（不受影响）。
    # S/A 不足 _TIER_MIN 只时用 B 档高分补足，避免某天 S/A 极少导致空仓。
    # v2.9.43（2026-09-24 左总"按模拟盘标准进行"）：**取消 B 档补位**。
    #   模拟盘只买 [A, S]（配置 `只买档位`），看板补进来的 B 档票模拟盘**一只都不碰**
    #   → 看板与模拟盘口径不一致。按"两边统一"改为**只留 S/A，不补 B**。
    #   代价：S/A 为 0 的日子（36 天里有 6 天）看板会 0 票 —— 左总已确认接受。
    #   （v2.9.42 起初筛改"粗筛直通"，池子大得多 → S/A 为 0 的概率已明显降低）
    #   回滚：`选股策略.yaml` 的 `档位.允许补B` 改 true。
    # v2.10.59（2026-10-17 全系统清理）：**档位过滤整段删除**。
    #   档位制度已于 v2.10.37 取消 ⇒ `档位.保留档位` / `允许补B` / `最少只数` 三个配置项**全部作废**；
    #   票**全量保留**，真正的筛选交给下游「分数门槛（`分数.最低分数`）+ 综合分排序」。
    #   回滚：从 `stock_picker.py.bak-取消SAB` 恢复本段（并同步恢复 `选股策略.yaml` 的 `档位` 段）。
    _kept = list(ai_result)

    # ══════════════════════════════════════════════════════════════
    # v2.8.0：游资式排序（用户 2026-09-18 定案："小盘、低位、业务正宗、无预期利空、有预期利好"）
    #   ① 排雷：AI 判「有潜在风险」→ 剔除（1249 条回测：有雷票 day3 均亏 −3.22%、
    #      亏超5%占比 10.8%，无雷仅 4.1% —— 尾部风险 2.6 倍，代价不对称，故"踢"而非"降权"）
    #   ② 市值硬过滤：只留配置区间（默认 20-100 亿）
    #      ⚠️ v2.9.34（2026-09-22 左总"该砍就砍"）：**兜底补足已关闭**（兜底只数 0）。
    #         原来区间内不足 10 只就按"离区间最近"补区间外的票 → 实测把长电科技(1293亿)/
    #         华天科技(609亿)/通富微电(975亿) 三只千亿股全捞回，市值过滤等于白做。
    #         现在区间内有几只算几只，没有就少推/空仓（宁缺毋滥）。
    #   ③ 位置硬过滤：距 60 日高点回撤 **≤ 0%（`位置.回撤下限`）** → 剔除
    #      ⚠️ v2.9.40（2026-09-23）：挑股环节（《05》）不看位置，dd=0（正在最高点）day3 −1.86%。
    #         左总定"**只删最极端**"（不抢模拟盘的活）→ 阈值 10→**0**，只剔"正在最高点"那批（~4%）。
    #         取不到回撤的票放行（不误杀）。
    #   ④ 低位：距 60 日高点回撤（**阈值型**：<25% 无区分度，≥25% 才加分）
    #   ⑤ 综合分 = 低位×0.5 + 业务正宗×0.2 + 有预期利好×0.2 + 小盘×0.1
    #   ⚠️ 参数全部在 `src/配置/选股策略.yaml`（用户明确"后面还要改"）—— 调参改那里，别改这里
    #   回测：1249 条基线胜率 44.9% → 综合分取前 30% 达 50.8%（回测/回测_五维全量.py）
    # ⚠️ 整段包 try：这是新增逻辑，**绝不能因为它的异常导致早盘选股失败、收不到推送**
    # ══════════════════════════════════════════════════════════════
    try:
        from src.工具.策略配置 import (get_strategy, cap_ok, cap_distance,
                                       score_of, should_drop_by_risk, is_high_position,
                                       is_risk_exempt)
        from src.工具.kline import batch_drawdown
        import asyncio as _asyncio
        _cfg = get_strategy()

        # ① 排雷（v2.9.41 起**先分池**：判有风险的进 _risky，符合豁免条件的稍后放回）
        #   旧做法"直接删"导致 9/23(7/7)、9/24(6/6) **连续两天 0 票**。
        _risky = [p for p in _kept if should_drop_by_risk(p.get("no_risk"), _cfg)]
        _kept = [p for p in _kept if not should_drop_by_risk(p.get("no_risk"), _cfg)]
        if _risky:
            logger.info(f"风险排雷: AI 判有潜在风险 {len(_risky)} 只"
                        f"（v2.9.41：A档+回撤≥25% 可豁免，全砍光则兜底回捞）")

        # ② 市值硬过滤（区间内保留；v2.9.34 起默认不兜底，见上方说明）
        _inside = [p for p in _kept if cap_ok(p.get("cap", 0), _cfg)]
        _outside = sorted((p for p in _kept if not cap_ok(p.get("cap", 0), _cfg)),
                          key=lambda x: cap_distance(x.get("cap", 0), _cfg))
        # ⚠️ v2.9.34：默认值由 10 → 0（与 选股策略.yaml / 策略配置.py._DEFAULTS 三处一致）
        _floor = int(_cfg.get("市值", {}).get("兜底只数", 0))
        if len(_inside) < _floor and _outside:
            _add = _outside[:_floor - len(_inside)]
            _inside += _add
            logger.info(f"市值过滤: 区间内仅 {len(_inside) - len(_add)} 只（不足 {_floor}）→ 按最近补齐 {len(_add)} 只")
        else:
            logger.info(f"市值过滤: 保留 {len(_inside)} 只（{_cfg['市值']['下限']}-{_cfg['市值']['上限']}亿），"
                        f"剔除区间外 {len(_outside)} 只")
        _kept = _inside
        # 被判"有风险"的池子同样过市值过滤（v2.9.41：豁免/兜底放回的票不能绕过市值关）
        _risky = [p for p in _risky if cap_ok(p.get("cap", 0), _cfg)]

        # ③④ 低位 + 综合分排序（v2.9.41：_risky 一并算 dd/综合分，供豁免判定与兜底排序用）
        _pool = _kept + _risky
        if _pool:
            _codes = [p["code"] for p in _pool]
            _dds = await _asyncio.to_thread(
                batch_drawdown, _codes, int(_cfg.get("低位", {}).get("回撤窗口", 60)))
            for p in _pool:
                p["drawdown"] = _dds.get(p["code"])
                p["composite"] = score_of(p["drawdown"], p.get("cap", 0),
                                          p.get("biz_ok"), p.get("has_catalyst"), _cfg)
                # ⚠️ 兜底票（市值在区间外、因区间内不足才补进来的）**必须垫底**，
                # 否则它会靠"低位"拿高分挤到榜首（模拟演练实测：250亿的票排到第 2）
                p["is_fallback"] = not cap_ok(p.get("cap", 0), _cfg)

            # ③-0 位置硬过滤（v2.9.40 引入 → **v2.9.44 起已关闭**，前移到初筛）
            #   ⚠️ 2026-09-24 左总："固定数值先除筛" → 位置是纯 K 线算的固定数值，
            #     移到《05》初筛做（`位置.初筛门槛`：dd ≤ 门槛 不进深筛；v2.9.44=25%，v2.9.52 改 10%）。
            #     本处由配置 `位置.剔除高位: false` **关闭**，避免同一规则出现在两处；
            #     代码保留以便回滚（改 true 即恢复）。
            #   历史依据（1249 条候选）：dd=0（正在最高点）day3 −1.86%、只 32.6% 上涨。
            #   ⚠️ 回撤取不到（None）→ 放行，不误杀（与 cap_ok 同语义）。
            _b4 = len(_kept)
            _kept = [p for p in _kept if not is_high_position(p.get("drawdown"), _cfg)]
            if len(_kept) < _b4:
                logger.info(f"位置过滤: 剔除 {_b4 - len(_kept)} 只（距60日高点回撤 ≤ "
                            f"{_cfg.get('位置', {}).get('回撤下限', 0)}%）")
            _risky = [p for p in _risky if not is_high_position(p.get("drawdown"), _cfg)]

            # ③-1 排雷豁免（v2.9.41，2026-09-24）：
            #   被判"有潜在风险"但 **回撤≥25% 且 A档** → **放回**（不砍）。
            #   依据（36 天完整链路 816 条 / 31 天逐日模拟）：这批 104 只第3日 **+4.64%**、
            #   亏超5% **仅 6.0%**（留下的 dd≥25 组是 +2.86% / 10.3%）→ 既赚得多、风险更小。
            #   方案对比：豁免后第3日超额 +0.436% → +1.190%、胜率 +3.3pp、亏超5% −1.1pp。
            _ex = [p for p in _risky if is_risk_exempt(p, _cfg)]
            if _ex:
                _ex_ids = {id(p) for p in _ex}
                for p in _ex:
                    p["is_risky_exempt"] = True
                _kept += _ex
                _risky = [p for p in _risky if id(p) not in _ex_ids]
                logger.info(f"排雷豁免: 低位(回撤≥{_cfg.get('利空', {}).get('豁免回撤下限', 25)}%)"
                            f"+{_cfg.get('利空', {}).get('豁免档位', 'A')}档 放回 {len(_ex)} 只")

            # ⑤ 全砍光兜底（v2.9.41）：排雷+豁免后**一只不剩** → 从被砍的里按综合分回捞 N 只
            #   ⚠️ 只在"0 只"时触发，平时完全不影响；专治 9/23、9/24 那种连续 0 票。
            #   配置 `利空.全砍光兜底只数`（0=不兜底）。
            _floor2 = int(_cfg.get("利空", {}).get("全砍光兜底只数", 3))
            if not _kept and _floor2 > 0 and _risky:
                _back = sorted(_risky, key=lambda x: -x.get("composite", 0))[:_floor2]
                for p in _back:
                    p["is_risky_exempt"] = True
                _kept = _back
                logger.warning(f"排雷兜底: 排雷后 0 只 → 按综合分回捞 {len(_back)} 只"
                               f"（配置 利空.全砍光兜底只数={_floor2}）")

            _kept.sort(key=lambda x: (x["is_fallback"], -x["composite"]))
            logger.info("综合分 Top10: " + "，".join(
                f"{p['code']}{p.get('name', '')}({p['composite']:.2f}|回撤{p.get('drawdown')}"
                f"|{p.get('cap', 0):.0f}亿"
                f"{'|兜底' if p['is_fallback'] else ''}"
                f"{'|豁免' if p.get('is_risky_exempt') else ''})"
                for p in _kept[:10]))
    except Exception as _e:
        logger.warning(f"v2.8.0 游资排序异常，已回退原顺序（不影响推送）: {type(_e).__name__} {_e}")

    return _kept[:limit]
