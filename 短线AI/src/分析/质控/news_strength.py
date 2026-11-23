"""
P8 消息力度评估 — 判断消息能否支撑1-3天持续上涨。

核心问题：消息来了→涨了→第二天还能继续涨吗？还是冲高回落一日游？

七个维度打分，总分10分，≥6分才认为有持续力度。

维度：
1. 催化剂级别 (0-2分): 国家级政策=2, 部委/产业=1.5, 公司重大=1, 普通=0.5
2. 预期差幅度 (0-2分): 大超预期(beat>20%)=2, 超预期(5-20%)=1.5, 符合=0.5, 不及=0
3. 落地周期 (0-1.5分): 多阶段渐进=1.5, 短期落地=1, 一次性公告=0.3
4. 产业链深度 (0-1.5分): 全产业链受益=1.5, 细分领域=1, 单一个股=0.5
5. 资金持续性逻辑 (0-1.5分): 机构配置型=1.5, 游资博弈型=1, 散户跟风型=0.3
6. 后续催化剂 (0-1分): 近期还有催化=1, 可能有=0.5, 孤立事件=0
7. 市场共鸣度 (0-0.5分): 单源内关联股票多+板块多+引发讨论=0.5, 部分关注=0.2, 无明显关联=0

判定：
- ≥7分: 🔥🔥🔥 强力度 — 大概率支撑3天上涨，可重仓(3-4成)
- 6-7分: 🔥🔥 中力度 — 支撑1-3天，标准仓位(2-3成)
- 4.5-6分: 🔥 弱力度 — 可能一日游，轻仓(1成)或观察
- <4.5分: ⚠️ 无持续力度 — 不推荐，冲高回落风险大

用法:
    from src.分析.质控.news_strength import evaluate_strength
    result = evaluate_strength(title, content, tags, tier, importance, expectation_gap)
    if result["can_sustain_3d"]:
        # 可以推荐1-3天持有
"""

from __future__ import annotations
import re
from typing import Any

# ══════════════════════════════════════════════════════════════════════════════
# 维度1: 催化剂级别
# ══════════════════════════════════════════════════════════════════════════════

# 国家级 — 持续性最强（资金会持续涌入，不会一天消化完）
NATIONAL_POLICY = [
    "国务院", "政治局", "中央经济工作会议", "国常会", "中央深改委",
    "央行", "降息", "降准", "LPR", "MLF", "存款准备金", "再贷款",
    "印花税", "IPO暂停", "金融委", "一行两会", "证监会主席",
]

# 部委级 — 力度次之（有持续性但不如国家级）
MINISTRY_POLICY = [
    "发改委", "工信部", "科技部", "商务部", "财政部",
    "新能源补贴", "芯片扶持", "光伏政策", "锂电政策",
    "减税", "产业基金", "专项债", "新基建",
]

# 公司重大 — 个股级别，持续性取决于事件本身
COMPANY_MAJOR = [
    "重大合同", "中标.*亿", "订单.*亿", "业绩.*增.*倍",
    "重组", "借壳", "控制权变更", "私有化",
    "重大突破", "自主研发.*成功", "量产",
    "涨价.*%", "提价", "供不应求",
]

# 普通新闻 — 持续性最弱
MINOR_NEWS = [
    "回购", "增持", "分红", "战略合作", "框架协议",
    "调研", "投资者关系", "互动易", "人事变动",
]


def _score_catalyst_level(title: str, content: str, tier: str) -> tuple[float, str]:
    """维度1: 催化剂级别评分。"""
    text = f"{title} {content or ''}"

    for kw in NATIONAL_POLICY:
        if kw in text:
            return (2.0, f"国家级政策({kw})")

    if tier == "S":
        return (1.8, f"S级消息")

    for kw in MINISTRY_POLICY:
        if kw in text:
            return (1.5, f"部委/产业政策({kw})")

    if tier == "A":
        return (1.2, f"A级消息")

    for kw in COMPANY_MAJOR:
        if re.search(kw, text):
            return (1.0, f"公司重大({kw})")

    for kw in MINOR_NEWS:
        if kw in text:
            return (0.5, f"普通公告({kw})")

    return (0.5, "普通新闻")


# ══════════════════════════════════════════════════════════════════════════════
# 维度2: 预期差幅度
# ══════════════════════════════════════════════════════════════════════════════

def _score_expectation_gap(gap_info: dict | None) -> tuple[float, str]:
    """维度2: 预期差幅度评分。

    大超预期=市场需要时间重新定价→持续性强。
    """
    if not gap_info:
        return (0.5, "无预期数据，默认中性")

    gap_type = gap_info.get("type", "none")
    gap_pct = gap_info.get("pct", 0)

    if gap_type == "beat":
        if gap_pct > 20:
            return (2.0, f"大超预期(beat {gap_pct}%)")
        elif gap_pct > 5:
            return (1.5, f"超预期(beat {gap_pct}%)")
        else:
            return (1.0, f"略超预期(beat {gap_pct}%)")
    elif gap_type == "inline":
        return (0.5, f"符合预期")
    elif gap_type == "miss":
        return (0.0, f"不及预期→利空")
    return (0.5, "无预期数据")


# ══════════════════════════════════════════════════════════════════════════════
# 维度3: 落地周期
# ══════════════════════════════════════════════════════════════════════════════

# 多阶段渐进 — 消息落地是分步的，持续催化
MULTI_STAGE = [
    "三年", "五年", "规划", "纲要", "方案", "试点", "首批",
    "分阶段", "逐步", "陆续", "一期.*二期", "阶段",
]

# 短期落地 — 近期有明确时间节点
SHORT_TERM = [
    "即日起", "已实施", "已落地", "已执行", "已通过",
    "正式.*发布", "印发", "生效", "实施日期",
    "本月", "下周", "近期", "年内",
]

# 一次性公告 — 出完就没了，没有后续
ONE_TIME = [
    "公告", "董事会决议", "股东大会", "回购报告书",
    "担保.*公告", "上市公告书", "法律意见书",
    "核查意见", "承诺函", "说明公告",
]


def _score_landing_cycle(title: str, content: str) -> tuple[float, str]:
    """维度3: 落地周期评分。

    多阶段渐进=资金可以分批介入→持续性强。
    一次性公告=利好出尽→持续性弱。
    """
    text = f"{title} {content or ''}"

    # 先排除一次性公告（巨潮公告类）
    for kw in ONE_TIME:
        if kw in text[:200]:  # 只看前面，标题里的公告关键词
            # 但如果同时有多阶段特征，说明不是简单的一次性公告
            if any(mkw in text for mkw in MULTI_STAGE):
                break
            if any(mkw in text for mkw in SHORT_TERM):
                return (1.0, "短期落地型公告")
            return (0.3, "一次性公告，无后续催化")

    for kw in MULTI_STAGE:
        if kw in text:
            return (1.5, f"多阶段渐进({kw})")

    for kw in SHORT_TERM:
        if kw in text:
            return (1.0, "短期内有明确落地节点")

    return (0.5, "落地周期不明")


# ══════════════════════════════════════════════════════════════════════════════
# 维度4: 产业链深度
# ══════════════════════════════════════════════════════════════════════════════

# 全产业链 — 上下游都被带动，资金会轮动
FULL_CHAIN = [
    "产业链", "上下游", "全链条", "供应链", "生态",
    "上游.*下游", "从.*到.*", "带动",
]

# 细分领域 — 只影响某个板块
SECTOR_LEVEL = [
    "板块", "行业", "赛道", "领域", "细分",
]


def _score_chain_depth(tags: list[str], title: str, content: str) -> tuple[float, str]:
    """维度4: 产业链深度评分。

    全产业链受益=资金轮动炒作→持续性强。
    单一公司=利好出完就散→持续性弱。
    """
    text = f"{title} {content or ''}"

    # 从标签看关联了多少股票和板块
    stock_count = sum(1 for t in tags if t.startswith("stock:"))
    sector_count = sum(1 for t in tags if t.startswith("sector:"))

    for kw in FULL_CHAIN:
        if re.search(kw, text):
            return (1.5, f"全产业链受益({kw})")

    if sector_count >= 3 and stock_count >= 5:
        return (1.3, f"多板块联动({sector_count}板块×{stock_count}股)")

    for kw in SECTOR_LEVEL:
        if kw in text and sector_count >= 2:
            return (1.0, f"细分领域联动({sector_count}板块)")

    if sector_count >= 2:
        return (0.8, f"多板块({sector_count}板块)")

    if stock_count >= 3:
        return (0.6, f"多股关联({stock_count}只)")

    return (0.5, "单一个股")


# ══════════════════════════════════════════════════════════════════════════════
# 维度5: 资金持续性逻辑
# ══════════════════════════════════════════════════════════════════════════════

# 机构配置型 — 机构买不是一天买完的，持续多日
INSTITUTIONAL = [
    "机构", "基金", "社保", "险资", "外资",
    "北向", "配置", "MSCI", "富时", "沪深300",
    "中证500", "ETF", "指数", "权重",
    "低估值", "价值", "蓝筹", "白马",
]

# 游资博弈型 — 游资快进快出，持续性取决于接力
SPECULATIVE = [
    "游资", "龙虎榜", "涨停", "连板", "打板",
    "题材", "概念", "炒作", "情绪",
]

# 散户跟风型 — 来得快去得也快
RETAIL = [
    "热搜", "刷屏", "网红", "微信群", "抖音",
    "自媒体", "大V",
]


def _score_capital_logic(title: str, content: str) -> tuple[float, str]:
    """维度5: 资金持续性逻辑评分。

    机构配置型资金不是一天买完的→持续性强。
    游资题材股来得快去得也快→持续性弱。
    """
    text = f"{title} {content or ''}"

    inst_hits = sum(1 for kw in INSTITUTIONAL if kw in text)
    spec_hits = sum(1 for kw in SPECULATIVE if kw in text)
    retail_hits = sum(1 for kw in RETAIL if kw in text)

    if inst_hits >= 2:
        return (1.5, f"机构配置型({inst_hits}个信号)")

    if inst_hits >= 1:
        return (1.2, "有机构关注迹象")

    # 政策类默认机构逻辑（降准降息=机构调仓）
    if any(kw in text for kw in ["降息", "降准", "LPR", "MLF", "存款准备金"]):
        return (1.5, "货币政策→机构配置型")

    if spec_hits >= 2:
        return (1.0, f"游资博弈型({spec_hits}个信号)")

    if spec_hits >= 1:
        return (0.7, "游资题材")

    if retail_hits >= 1:
        return (0.3, "散户跟风型，持续性差")

    return (0.5, "资金逻辑不明")


# ══════════════════════════════════════════════════════════════════════════════
# 维度6: 后续催化剂
# ══════════════════════════════════════════════════════════════════════════════

# 后续还有催化 — 消息是系列事件的一部分，后面还有
FOLLOW_UP = [
    "后续", "进一步", "细则", "配套", "落地文件",
    "等待.*公布", "即将.*发布", "持续关注",
    "数据.*公布", "财报", "年报", "季报.*月",
    "二期", "三期", "下一阶段", "下一轮",
    "后续.*会议", "审议", "表决",
]


def _score_follow_up(title: str, content: str) -> tuple[float, str]:
    """维度6: 后续催化剂评分。

    后续还有事件=市场会持续关注→持续性强。
    孤立事件=出完就没有了→持续性弱。
    """
    text = f"{title} {content or ''}"

    for kw in FOLLOW_UP:
        if re.search(kw, text):
            return (1.0, f"后续还有催化({kw})")

    # 政策类默认有后续（细则+配套文件+地方跟进）
    if any(kw in text for kw in ["国务院", "政治局", "国常会", "发改委", "工信部"]):
        return (0.5, "政策通常有后续配套→可能有催化")

    return (0.0, "看似孤立事件")


# ══════════════════════════════════════════════════════════════════════════════
# 维度7: 市场共鸣度
# ══════════════════════════════════════════════════════════════════════════════

def _score_market_resonance(
    tags: list[str],
    importance: int,
) -> tuple[float, str]:
    """维度7: 市场共鸣度评分。

    单条消息内关联的股票数量+板块数量+重要性=消息自身的传播潜力。
    不再依赖多源交叉确认（单点穿透范式）。
    """
    score = 0.0
    reasons = []

    # 关联股票数反映消息覆盖面
    stock_count = sum(1 for t in tags if t.startswith("stock:"))
    if stock_count >= 5:
        score += 0.25
        reasons.append(f"{stock_count}股关联(覆盖面广)")
    elif stock_count >= 3:
        score += 0.15
        reasons.append(f"{stock_count}股关联")

    # 关联板块数反映产业链深度
    sector_count = sum(1 for t in tags if t.startswith("sector:"))
    if sector_count >= 3:
        score += 0.15
        reasons.append(f"{sector_count}板块联动")
    elif sector_count >= 2:
        score += 0.1
        reasons.append(f"{sector_count}板块")

    if importance >= 8:
        score += 0.1
        reasons.append("高重要性")

    reasons_str = "; ".join(reasons) if reasons else "消息自身关联度一般"
    return (min(score, 0.5), reasons_str)


# ══════════════════════════════════════════════════════════════════════════════
# 综合评估
# ══════════════════════════════════════════════════════════════════════════════

def evaluate_strength(
    title: str,
    content: str = "",
    tags: list[str] | None = None,
    tier: str = "B",
    importance: int = 5,
    expectation_gap: dict | None = None,
) -> dict[str, Any]:
    """综合评估消息的持续力度（单点穿透范式）。

    Args:
        title: 消息标题
        content: 消息正文
        tags: 消息标签
        tier: SABC分级
        importance: 重要性评分
        expectation_gap: 预期差数据 {"type": "beat/inline/miss", "pct": float}

    Returns:
        {
            "total_score": float,        # 0-10分
            "grade": str,                # "强力度"/"中力度"/"弱力度"/"无持续力度"
            "can_sustain_3d": bool,      # 能否支撑3天上涨
            "can_sustain_1d": bool,      # 能否支撑1天上涨
            "position_advice": str,      # 仓位建议
            "dimensions": {              # 七个维度的详细结果
                "catalyst_level": {...},
                "expectation_gap": {...},
                "landing_cycle": {...},
                "chain_depth": {...},
                "capital_logic": {...},
                "follow_up": {...},
                "market_resonance": {...},
            },
            "summary": str,              # 一句话总结
            "risk_warning": str,         # 风险提示
        }
    """
    if tags is None:
        tags = []

    # ── 七个维度打分 ──
    dim1_score, dim1_reason = _score_catalyst_level(title, content, tier)
    dim2_score, dim2_reason = _score_expectation_gap(expectation_gap)
    dim3_score, dim3_reason = _score_landing_cycle(title, content)
    dim4_score, dim4_reason = _score_chain_depth(tags, title, content)
    dim5_score, dim5_reason = _score_capital_logic(title, content)
    dim6_score, dim6_reason = _score_follow_up(title, content)
    dim7_score, dim7_reason = _score_market_resonance(tags, importance)

    total = round(
        dim1_score + dim2_score + dim3_score + dim4_score
        + dim5_score + dim6_score + dim7_score, 1
    )

    # ── 判定 ──
    if total >= 7:
        grade = "强力度 🔥🔥🔥"
        can_sustain_3d = True
        can_sustain_1d = True
        position_advice = "可重仓3-4成，持有2-3天"
        risk_warning = "高确定性，但仍需止损纪律（跌破3%或开盘价必出）"
    elif total >= 6:
        grade = "中力度 🔥🔥"
        can_sustain_3d = True
        can_sustain_1d = True
        position_advice = "标准仓位2-3成，持有1-3天"
        risk_warning = "确定性中等，止损不能放松"
    elif total >= 4.5:
        grade = "弱力度 🔥"
        can_sustain_3d = False
        can_sustain_1d = True
        position_advice = "轻仓1成，次日不强就出"
        risk_warning = "⚠️ 可能一日游，冲高回落风险较大，不建议追高"
    else:
        grade = "无持续力度 ⚠️"
        can_sustain_3d = False
        can_sustain_1d = False
        position_advice = "不推荐买入，仅观察"
        risk_warning = "🚨 大概率一日游，追入容易站岗"

    # ── 一句话总结 ──
    dims_sorted = sorted(
        [
            ("催化剂级别", dim1_score, dim1_reason),
            ("预期差", dim2_score, dim2_reason),
            ("落地周期", dim3_score, dim3_reason),
            ("产业链深度", dim4_score, dim4_reason),
            ("资金持续性", dim5_score, dim5_reason),
            ("后续催化", dim6_score, dim6_reason),
            ("市场共鸣", dim7_score, dim7_reason),
        ],
        key=lambda x: x[1], reverse=True,
    )
    strengths = [f"{name}({score:.1f})" for name, score, _ in dims_sorted if score >= 1.0]
    weaknesses = [f"{name}({score:.1f})" for name, score, _ in dims_sorted if score < 0.5]

    summary = f"{grade} 总分{total:.1f}/10"
    if strengths:
        summary += f" | 优势: {', '.join(strengths[:3])}"
    if weaknesses:
        summary += f" | 短板: {', '.join(weaknesses[:3])}"

    return {
        "total_score": total,
        "grade": grade,
        "can_sustain_3d": can_sustain_3d,
        "can_sustain_1d": can_sustain_1d,
        "position_advice": position_advice,
        "dimensions": {
            "catalyst_level": {"score": dim1_score, "reason": dim1_reason, "weight": "0-2分"},
            "expectation_gap": {"score": dim2_score, "reason": dim2_reason, "weight": "0-2分"},
            "landing_cycle": {"score": dim3_score, "reason": dim3_reason, "weight": "0-1.5分"},
            "chain_depth": {"score": dim4_score, "reason": dim4_reason, "weight": "0-1.5分"},
            "capital_logic": {"score": dim5_score, "reason": dim5_reason, "weight": "0-1.5分"},
            "follow_up": {"score": dim6_score, "reason": dim6_reason, "weight": "0-1分"},
            "market_resonance": {"score": dim7_score, "reason": dim7_reason, "weight": "0-0.5分"},
        },
        "summary": summary,
        "risk_warning": risk_warning,
    }


def format_strength_report(result: dict) -> str:
    """格式化为推送消息用的文本。"""
    if not result:
        return ""

    dims = result.get("dimensions", {})
    dim_order = [
        ("catalyst_level", "🏛️ 催化剂级别"),
        ("expectation_gap", "📊 预期差"),
        ("landing_cycle", "📅 落地周期"),
        ("chain_depth", "🔗 产业链深度"),
        ("capital_logic", "💰 资金持续性"),
        ("follow_up", "🔮 后续催化"),
        ("market_resonance", "📢 市场共鸣"),
    ]

    max_score = {"catalyst_level": 2, "expectation_gap": 2, "landing_cycle": 1.5,
                 "chain_depth": 1.5, "capital_logic": 1.5, "follow_up": 1, "market_resonance": 0.5}

    lines = ["## 💪 消息力度评估", ""]

    # 总评
    lines.append(f"### {result['grade']} | 总分 {result['total_score']}/10 | {result['position_advice']}")
    lines.append("")

    # 七个维度（可视化进度条）
    for key, label in dim_order:
        d = dims.get(key, {})
        score = d.get("score", 0)
        mx = max_score.get(key, 1)
        pct = min(score / mx, 1.0) if mx > 0 else 0
        bar_len = 10
        filled = int(pct * bar_len)
        bar = "█" * filled + "░" * (bar_len - filled)
        lines.append(f"{label}: {bar} {score}/{mx} — {d.get('reason', '')}")

    lines.append("")
    lines.append(f"### ⚠️ {result['risk_warning']}")
    lines.append(f"> {result['summary']}")

    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# 快速测试
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    # 测试1: 国家级政策 — 应该给高分
    r1 = evaluate_strength(
        title="国务院印发新能源汽车产业发展规划(2025-2030)",
        content="国务院正式印发新能源汽车产业发展规划，提出到2030年新能源汽车渗透率达到60%，配套充电桩建设目标500万个。发改委、工信部将出台配套细则。",
        tags=["cat:政策", "sector:新能源", "sector:汽车", "sector:充电桩",
              "stock:300750", "stock:002594", "stock:601012", "stock:600104"],
        tier="S",
        importance=9,
    )
    print(format_strength_report(r1))
    print("\n" + "=" * 60 + "\n")

    # 测试2: 公司回购公告 — 应该给低分
    r2 = evaluate_strength(
        title="锋龙股份(002931) 关于首次回购公司股份的公告",
        content="公司通过集中竞价方式首次回购公司股份10万股，占公司总股本的0.05%。",
        tags=["cat:公司", "stock:002931"],
        tier="B",
        importance=4,
    )
    print(format_strength_report(r2))
    print("\n" + "=" * 60 + "\n")

    # 测试3: 产业利好 — 中等分数
    r3 = evaluate_strength(
        title="AI芯片供不应求，英伟达上调Q3营收指引",
        content="英伟达发布Q2财报超预期20%，Q3营收指引大幅上调至300亿美元。国内AI算力产业链持续受益。",
        tags=["cat:外盘", "cat:行业", "sector:人工智能", "sector:半导体",
              "stock:688256", "stock:688041", "stock:300474"],
        tier="A",
        importance=8,
    )
    print(format_strength_report(r3))
