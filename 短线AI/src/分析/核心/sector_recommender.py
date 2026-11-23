"""
共享板块推荐引擎 — 看板与微信推送共用的 AI 六问穿透选板块。

两个看板（短线看板/消息看板）的 hot_sectors 和 微信推送（9:00早盘扫描/8:30盘前简报）
都调用本模块，保证两端推荐完全一致：
  看好的板块（带理由，排最前）> 普通板块（按热度）> 回避板块（排最后）。

流程：collect_sectors(加权统计+收集标题) → build_sector_items(热度卡) 
     → recommend_sectors(AI六问穿透，30分钟缓存) → apply_ai_flags(打标) → sort_sector_items(排序)
"""

import re
import time as _t
from collections import Counter

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# AI板块推荐 30 分钟缓存（看板60s刷新+推送调用，避免频繁调AI）
_sector_ai_cache = {"ts": 0.0, "data": {}}


# ══════════════════════════════════════════════════════════════
# v2.10.33（左总 2026-10-12：「消息看板的板块和短线看板的板块排名不一样」）：
#   **两个看板的板块排序口径统一** —— 以【AI 板块看好度分】(`.sector_scores.json`) 为准。
#   本组常量 + `hot_sw1_rank()` 是**唯一口径来源**，别再各写一份：
#     · 消息看板 `/api/v1/stats/hot_sectors` → 用它筛出侧栏「热门板块」
#     · 短线看板 `/api/v1/board/links`       → 用它给顶部一级板块条排序
#   改动这里 = 两个看板同时改。
# ══════════════════════════════════════════════════════════════
HOT_MIN_SCORE = 50          # 低于此分不上榜（"间接受益/催化一般"）
HOT_TOP_N = 5               # 最多几个（左总 2026-09-23："看板展示5个就5个就行"）
HOT_RISK_WORDS = ("风险", "跟风", "蹭概念", "已兑现", "无独家")


def hot_sw1_rank(scores_doc: dict) -> list[str]:
    """`.sector_scores.json` 内容 → 板块看好度顺序（两看板共用）。

    🔴 v2.10.111（2026-10-21 左总"申万三级全部取消"）：
      原来这里用 `to_sw1_display()` 把板块名**归并到申万一级显示名**，
      而板块名早就换成同花顺了 ⇒ **申万表会篡改同花顺名字**：
        「电池」→「新能源」、「券商」被并成「非银金融」、「基建」…（都是错的）。
      同花顺本身就是**扁平的两类**（行业 90 + 概念 375），没有"三级→一级"这层，
      ⇒ **直接用原名**，不做任何归并。
    """
    order: list[str] = []
    for s in (scores_doc.get("sectors") or []):
        try:
            sc = int(s.get("score") or 0)
        except (TypeError, ValueError):
            sc = 0
        if sc < HOT_MIN_SCORE:
            continue
        if any(w in str(s.get("reason") or "") for w in HOT_RISK_WORDS):
            continue
        disp = str(s.get("sector") or "").strip()      # 同花顺原名，不转换
        if disp and disp not in order:
            order.append(disp)
        if len(order) >= HOT_TOP_N:
            break
    return order


def collect_sectors(items) -> tuple[Counter, dict, dict]:
    """从新闻条目统计板块热度（S/A级消息加权×2），收集每个板块代表标题+正文。

    返回: (sector_counter, sector_titles, sector_contents)
    """
    sector_counter: Counter = Counter()
    sector_titles: dict[str, list] = {}
    sector_contents: dict[str, list] = {}
    for item in items:
        for tag in item.tags:
            if tag.startswith("sector:"):
                sector = tag[7:]
                weight = 2 if (item.tier in ("S", "A")) else 1
                sector_counter[sector] += weight
                if sector not in sector_titles:
                    sector_titles[sector] = []
                    sector_contents[sector] = []
                if len(sector_titles[sector]) < 3 and (item.title or ""):
                    sector_titles[sector].append(item.title[:60])
                    # 正文细节（AI六问判断板块受益需要看内容）
                    if len(sector_contents[sector]) < 2 and (item.content or ""):
                        sector_contents[sector].append(item.content[:200])
    return sector_counter, sector_titles, sector_contents


def build_sector_items(sector_counter: Counter, limit: int) -> list[dict]:
    """热度分 = 加权提及，满分100，输出卡片结构（recommended/avoided 默认 False）。"""
    max_val = sector_counter.most_common(1)[0][1] if sector_counter else 1
    sector_items = []
    for sector, score in sector_counter.most_common(limit * 2):
        heat = min(100, int(score / max_val * 100))
        icon = "🔥" if heat >= 80 else ("⭐" if heat >= 50 else ("📌" if heat >= 30 else "·"))
        sector_items.append({
            "sector": sector, "mentions": score, "heat": heat,
            "icon": icon, "recommended": False, "reason": "", "avoided": False,
        })
    return sector_items


async def recommend_sectors(sector_items: list, sector_titles: dict, sector_contents: dict | None = None) -> dict:
    """AI单点穿透六问选板块 — 输出 看好的板块(带理由) + 回避的板块。30分钟缓存。"""
    global _sector_ai_cache
    now = _t.time()
    if _sector_ai_cache["data"] and now - _sector_ai_cache["ts"] < 1800:
        return _sector_ai_cache["data"]

    # ── v2.10.28（左总）：AI 预计算旁路（板块推荐）──
    from src.分析.核心.预计算 import get as _pre
    _sa = _pre("sector_advice")
    if _sa:
        logger.info("板块推荐：用预计算结果（未调 LLM）")
        return _sa

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        return {}

    try:
        from src.分析.核心.llm_client import llm_client
        from src.分析.核心.personalized import get_personalized_prefix
        persona = get_personalized_prefix()

        # 构建候选板块上下文（标题+正文，供六问穿透判断）
        ctx_parts = []
        for i, s in enumerate(sector_items[:15], 1):
            titles = "；".join(sector_titles.get(s["sector"], [])[:2])
            contents = "；".join((sector_contents or {}).get(s["sector"], [])[:2])[:200]
            if contents:
                ctx_parts.append(f"{i}. {s['sector']} [{s['heat']}热度]\n   代表消息: {titles}\n   内容: {contents}")
            else:
                ctx_parts.append(f"{i}. {s['sector']} [{s['heat']}热度]\n   代表消息: {titles}")
        ctx = "\n\n".join(ctx_parts)

        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是板块选股官。基于候选板块的消息面，用单点穿透六问判断哪些板块值得看好：\n"
                "① 改变了什么？② 幅度多大？③ 谁直接受益？④ 落地周期？⑤ 市场定价多少？⑥ 逻辑有没有漏洞？\n\n"
                "铁律：\n"
                "- 只看好有明确受益逻辑的板块（政策/涨价/突破/产业催化/业绩超预期）\n"
                "- 消息多但无直接受益逻辑的板块 → 放回避或不选\n"
                "- 不确定但有逻辑 → 可以选，给理由\n"
                'JSON: {"看好的板块":[{"sector":"板块名","reason":"一句话理由"}],"回避的板块":["板块名"]}'
            ),
            user_prompt=f"候选板块（六问穿透，选出值得看好的并说明理由）：\n{ctx}",
            max_tokens=900,
        )
        _sector_ai_cache["ts"] = now
        _sector_ai_cache["data"] = result
        return result
    except Exception:
        return {}


def apply_ai_flags(sector_items: list, ai: dict) -> list[dict]:
    """把AI结果标到卡片上：看好的带 reason，回避的打 avoided 标记。"""
    liked = {s.get("sector"): s.get("reason", "") for s in (ai.get("看好的板块") or []) if s.get("sector")}
    avoided = set(ai.get("回避的板块") or [])
    for s in sector_items:
        if s["sector"] in liked:
            s["recommended"] = True
            s["reason"] = liked[s["sector"]]
        if s["sector"] in avoided:
            s["avoided"] = True
    return sector_items


def sort_sector_items(sector_items: list) -> list[dict]:
    """排序：看好的排最前（同档按热度降序），其次普通，回避的排最后。原地排序。"""
    sector_items.sort(key=lambda x: (not x["recommended"], x["avoided"], -x["heat"]))
    return sector_items


# ══════════════════════════════════════════════════════════════════════
# v2.7.88：行业看好度打分 —— 统一板块口径（名字/分数/顺序 三统一）
# ──────────────────────────────────────────────────────────────────────
# 背景：原 hot_sectors 用的是"消息统计的粗板块"（半导体/石油石化），而推股用的是
# 板块名（同花顺行业/概念，v2.10.111 起申万三级已移除），两看板"按看好度排序"口径统一
# 完全落空、退化成"按票数排"，把 5 只全跌的板块排到最前。
# 本函数让 AI 直接对"受益链推出来的行业"打 0-100 看好度分；顶部板块栏与今日追踪
# 分组共用这一份数据，从此只有一个板块榜、一套分数、一个顺序。
# ══════════════════════════════════════════════════════════════════════
_industry_score_cache = {"ts": 0.0, "data": []}


# ══════════════════════════════════════════════════════════════════════
# v2.7.99：风险提示反向扣分 —— "AI 自己说的风险"必须打进分数
# ──────────────────────────────────────────────────────────────────────
# 背景（2026-09-18 实盘教训）：AI 给「印制电路板」写理由时自己就标了
# "但需注意市场可能已部分定价"，却照样打 75 分排第一 → 当日该板块 -0.96% 全市场垫底。
# 而它写的风险提示、打分是两张皮：理由里承认"已定价/未落地/受益间接"，分数上毫无体现。
# 本段把理由里的风险表述正则匹配成扣分，让"自己都说了有风险的板块"自动降档，
# 不再占据榜首。只降档、不改入选（入选由 ai_penetration 的独立事件共振度决定）；
# 扣分明细写回 reason，看板上能直接看到降了几档、因为哪句话。
# ══════════════════════════════════════════════════════════════════════
# 分档依据 = 该风险对"次日还能不能涨"的杀伤力，不是严重程度。
# (正则, 扣分, 标签)
_RISK_PATTERNS = [
    # 重度 40：利好已被市场吃掉 —— 短线进去就是接盘位，最强反向信号
    (r"已部分定价|已被?市场?定价|已提前?炒作|price\s*in|已兑现|利好出尽|已出尽"
     r"|前期已涨|已大涨|涨幅已大|处于高位|历史高位|已充分反映|已反映", 40, "已定价/已兑现"),
    # 中度 15：逻辑还没落地 —— 有想象空间但不硬，次日兑现概率低
    (r"不明确|不确定|尚不|未落地|落地周期长|周期较长|规模有限|规模尚|力度中等|力度一般"
     r"|有待|需观察|需验证|存疑|可能不及|预期已|尚待|仍在早期|偏早期", 15, "逻辑未落地"),
    # 轻度 8：受益路径不直接 —— 涨也是跟着别人涨，弹性弱
    (r"间接|较间接|偏弱|跟风|衍生|蹭概念|沾边|配套|非核心|传导较远|次序靠后", 8, "受益不直接"),
]

# 封顶：三类风险同时命中最多扣 55，避免把板块直接打成 0（0 分失去信息量）
_RISK_PENALTY_CAP = 55


def _risk_penalty(reason: str) -> tuple:
    """从 AI 写的理由里识别风险表述 → (扣分合计, 命中标签)。

    纯函数（无 IO），便于单测。没命中返回 (0, "")。
    同一模式只计一次（用 re.search 而非 findall），避免一句话里重复扣。
    """
    if not reason:
        return 0, ""
    total, hits = 0, []
    for pat, pen, label in _RISK_PATTERNS:
        if re.search(pat, reason):
            total += pen
            hits.append(label)
    return min(total, _RISK_PENALTY_CAP), "、".join(hits)


async def score_industries(sectors: list, ctx_map: dict | None = None,
                           use_cache: bool = True) -> list:
    """AI 对给定行业逐个打 0-100「看好度分」+ 一句话理由。

    Args:
        sectors: 板块名列表（同花顺行业/概念，一般来自 picks 的 conduction_sector 去重）
        ctx_map: {行业名: [代表消息标题, ...]}，供 AI 判断依据（可缺省）
        use_cache: 默认 1800 秒内复用（看板 60s 刷新不重复烧钱）
    Returns:
        [{"sector": 行业名, "score": 0-100, "reason": "一句话"}]，按分数降序
        （sector 一定回填成入参里的原名，避免 AI 改写导致又对不上）
    """
    global _industry_score_cache
    sectors = [s for s in (sectors or []) if s]
    if not sectors:
        return []

    now = _t.time()
    if use_cache and _industry_score_cache["data"] and now - _industry_score_cache["ts"] < 1800:
        return _industry_score_cache["data"]

    # ── v2.10.28（左总）：AI 预计算旁路（板块看好度打分）──
    from src.分析.核心.预计算 import get as _pre
    _is = _pre("industry_scores")
    if _is:
        logger.info(f"板块打分：用预计算结果 {len(_is)} 个（未调 LLM）")
        return _is

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        return []

    try:
        from src.分析.核心.llm_client import llm_client
        from src.分析.核心.personalized import get_personalized_prefix
        persona = get_personalized_prefix()

        ctx_parts = []
        for i, sec in enumerate(sectors[:20], 1):
            titles = "；".join((ctx_map or {}).get(sec, [])[:3])[:220]
            ctx_parts.append(f"{i}. {sec}" + (f"\n   依据: {titles}" if titles else ""))
        ctx = "\n".join(ctx_parts)

        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是板块选股官。给下面每个行业打一个 0-100 的「看好度分」——"
                "分数越高 = 这个行业今天上涨的概率越大。\n"
                "打分依据：① 消息是不是真利好 ② 力度多大（政策/涨价/订单/技术突破）"
                "③ 是否首次披露、有没有被提前炒作 ④ 受益路径是否直接明确 ⑤ 独家催化还是板块跟风\n"
                "铁律：\n"
                "- 只反映「利好逻辑强度」，不预测大盘涨跌、不写\"涨不涨\"结论\n"
                "- 纯蹭概念 / 旧闻重发 / 跟风无独立催化 → 低分（30 以下）\n"
                "- 首次披露的明确催化 / 直接受益龙头 → 高分（70 以上）\n"
                'JSON: {"板块":[{"sector":"行业名","score":整数0-100,"reason":"一句话理由"}]}'
            ),
            user_prompt=f"待打分的行业（{len(sectors[:20])}个）：\n{ctx}",
            max_tokens=900,
        )

        # 名字回填：AI 可能改写行业名 → 映射回入参原名，否则看板又匹配不上
        pool = list(sectors)

        def _match(nm: str):
            if nm in pool:
                return nm
            for x in pool:
                if x and (x in nm or nm in x):
                    return x
            return None

        out = []
        for s in (result.get("板块") or []):
            nm = str(s.get("sector") or "").strip()
            m = _match(nm)
            if not m:
                continue
            try:
                sc = int(str(s.get("score", "")).strip())
            except (TypeError, ValueError):
                sc = 0
            _raw = max(0, min(100, sc))
            _rs = str(s.get("reason") or "").strip()
            # v2.7.99：AI 理由里的风险表述 → 反向扣分降档
            _pen, _hit = _risk_penalty(_rs)
            _final = max(0, _raw - _pen)
            if _pen:
                _rs = f"{_rs} ⟦风险降档-{_pen}：{_hit}⟧"
            out.append({"sector": m, "score": _final, "raw_score": _raw,
                        "reason": _rs[:120]})
        out.sort(key=lambda x: -x["score"])
        if any(x["score"] != x["raw_score"] for x in out):
            logger.info("板块看好度风险降档: " + "；".join(
                f"{x['sector']} {x['raw_score']}→{x['score']}"
                for x in out if x["score"] != x["raw_score"]
            ))
        _industry_score_cache["ts"] = now
        _industry_score_cache["data"] = out
        return out
    except Exception:
        return []
