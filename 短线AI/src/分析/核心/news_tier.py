"""
消息分级 — S/A/B/C四级，基于单点穿透逻辑。

⚠️ v2.7.68 职责厘清（关键）：
- 本模块负责【消息】的 S/A/B/C 分级（展示层：消息看板/板块热度权重），
  用关键词轻量标注消息重要性，这是合理的、轻量的。
- 与【股票】的 S/A/B 档位（选股）是两回事——选股的股票档位已由 AI 六问输出 grade 决定
  （v2.7.60 关键词打分退役），本模块的 classify 不再参与选股定档。

S级: 秒级反应，单点穿透即推（国务院/央行/政治局级别）
A级: 快速响应（部委/产业/价格异动/订单）
B级: 正常流程
C级: 桌面观察，不推微信（利空/噪音/公司小公告）
"""

from typing import Optional


# S级关键词 — 国务院/央行/政治局级别（v2.7.68 恢复：消息看板分级展示用）
# v2.7.18：部委级核心政策（发改委/工信部等）也升 S 级（用户"部委级算S"，S 候选池扩大）
S_KEYWORDS = [
    "国务院", "政治局", "中央经济工作会议", "央行降息", "央行降准",
    "逆回购利率", "MLF利率", "LPR", "存款准备金", "再贷款",
    "证监会主席", "超预期降息", "超预期降准", "重大政策",
    "国常会", "中央深改委", "金融委", "一行两会",
    "印花税", "IPO暂停", "再融资新规", "减持新规",
    # v2.7.18 部委级（原 A 级）：
    "发改委", "工信部", "科技部", "商务部", "财政部",
    "国资委", "住建部", "交通运输部", "农业农村部", "能源局", "证监会", "央行",
]

# A级关键词 — 部委/产业/价格异动/订单（v2.7.68 恢复）
A_KEYWORDS = [
    "发改委", "工信部", "科技部", "商务部", "财政部",
    "新能源补贴", "芯片扶持", "光伏政策", "锂电政策",
    "涨价", "价格上调", "报价上调", "暴涨", "跳涨",
    "突破", "首次", "量产", "商用", "获批",
    "超预期", "大超预期", "数据公布",
    "中标", "签约", "大单", "订单",  # 订单利好，重要性≥7则为A级
]

# C级关键词 — 个股小公告/噪音/利空（存档不推微信）
C_KEYWORDS = [
    "回购", "增持", "减持计划", "股份变动",
    "人事变动", "董事会决议", "股东大会",
    "战略合作", "框架协议",
    "调研", "投资者关系", "互动易",
    "股票交易异常波动", "风险提示",
    # ── 巨潮噪音 ──
    "担保", "对外担保", "提供担保",
    "章程", "章程修订",
    "法律意见书", "核查意见",
    "独立意见", "独立董事",
    "补充公告", "更正公告",
    "募集资金", "募集资金使用",
    "注销", "回购注销",
    "监事", "监事会",
]


def classify(title: str, content: str, tags: list[str], importance: int) -> str:
    """对消息进行 S/A/B/C 分级（v2.7.68 恢复 S/A 利好关键词，只用于消息展示/板块热度）。

    ⚠️ 本函数只用于【消息】分级展示，不参与【股票】选股定档（股票档位由 AI 六问定）。

    Args:
        title: 标题
        content: 正文
        tags: 已有标签(含cat:xxx)
        importance: 重要性评分 0-10

    Returns:
        "S" | "A" | "B" | "C"
    """
    full_text = f"{title} {content}"

    # ── S级检测 ──
    is_policy = any(t == "cat:政策" for t in tags)
    has_s_keyword = any(kw in full_text for kw in S_KEYWORDS)

    if is_policy and (importance >= 8 or has_s_keyword):
        return "S"
    if has_s_keyword and importance >= 7:
        return "S"

    # ── A级检测 ──
    has_a_keyword = any(kw in full_text for kw in A_KEYWORDS)
    is_industry = any(t in ("cat:行业", "cat:外盘") for t in tags)

    if is_industry and importance >= 7:
        return "A"
    if has_a_keyword and importance >= 7:
        return "A"
    if importance >= 8:
        return "A"

    # ── C级检测 ──
    has_c_keyword = any(kw in full_text for kw in C_KEYWORDS)
    is_company = any(t == "cat:公司" for t in tags)

    if is_company and importance < 6:
        return "C"
    if has_c_keyword and not has_s_keyword and not has_a_keyword and importance < 6:
        return "C"
    if importance <= 4:
        return "C"

    # ── 默认B级 ──
    return "B"


def tier_label(tier: str) -> str:
    """分级标签。"""
    return {"S": "🚨S级·秒推", "A": "🔴A级·快速", "B": "🟡B级·正常", "C": "⚪C级·观察"}.get(tier, "❓")


def should_push_wechat(tier: str) -> bool:
    """该级别是否推微信。C级不推微信。"""
    return tier != "C"


# ═══════════════════════════════════════════════════════════════════
# 注：原来的 min_sources_for_tier 已废弃。
# 单点穿透式验证不再用源数量作为分级/推送门槛。
# 多源的角色已变：不是交叉确认，而是"图景拼接"——
# 各源独立穿透后拼成完整产业链逻辑。
# ═══════════════════════════════════════════════════════════════════
