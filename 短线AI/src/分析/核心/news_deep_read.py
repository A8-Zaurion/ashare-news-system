# -*- coding: utf-8 -*-
"""
消息精读（v2.7.67，三步分层重构的第①步）——AI调用A。

职责：对初筛后的每条好消息，读透消息本身（不推股票），输出：
- q1 改了啥（政策/价格/供需的具体变化）
- q2 幅度（对产业/业绩的影响多大）
- q4 周期（多久兑现、几天内发酵到股价）
- q6 漏洞（最大风险、什么情况下逻辑被推翻）
- 落地性（首次新信息 vs 之前预告过的落地兑现）

目的：
1. 把六问里"消息侧"的问题（q1/q2/q4/q6 + 落地性）上移到消息层，只读一次
2. 加强"落地性/过时"检验（用户要求：确保预期、落地性、过时的检验）
3. 产出"精读后的消息"，供下游"受益链推断"使用，也展示给用户看

与六问的关系：六问瘦身后只做"股票侧"（q5定价 + grade定档 + relation），
不再重复读消息（q1/q2/q3/q4/q6 都在本模块做掉）。
"""
import time

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# 30分钟缓存（同窗口共享，避免重复读同一批消息）
_cache: dict = {"ts": 0.0, "data": {}, "key": ""}
_CACHE_TTL = 1800

# 批量大小（一次喂给 AI 的消息条数）
# v2.7.93：批次 20 → 6。原因：单批 20 条 + max_tokens=4000 会让 AI 输出被截断 →
# 实测 2026-09-15 `消息精读: 40条 → 精读20条`（丢一半）、09-16 `29条 → 9条`（丢 69%）。
# 每条要输出 q1/q2/q4/q6/landing/landing_note/policy_level 七个字段 ≈ 200+ tokens，20 条远超 4000。
# 6 条 ≈ 1300 tokens，留足余量。⚠️ 改这个值必须同步核对 token 预算，别调回 20。
_BATCH_SIZE = 6
# 单批精读的 token 上限（v2.7.93：4000 → 8000，给 6 条输出留足空间）
_READ_MAX_TOKENS = 8000


def _cache_key() -> str:
    import datetime as _dt
    now = _dt.datetime.now()
    return f"{now:%Y-%m-%d}-{now.hour}"


def _news_fp(item) -> str:
    """消息指纹（与 ai_news_filter 同口径）。"""
    import re
    t = re.sub(r"[\s\W_]+", "", (getattr(item, "title", "") or ""))[:30]
    if len(t) >= 6:
        return t
    return re.sub(r"[\s\W_]+", "", (getattr(item, "content", "") or ""))[:40]


async def deep_read_news(good_news: list) -> list[dict]:
    """对初筛后的好消息逐条精读，返回 [{"code","title","q1","q2","q4","q6","landing",...}]。

    Args:
        good_news: ai_news_filter 挑出的好消息（NewsItem 列表）

    Returns:
        精读结果列表，每条含：title/q1/q2/q4/q6/落地性/落地性说明。
        失败返回 []（下游受益链会回退用原始消息）。
    """
    if not good_news:
        return []

    from src.配置.settings import settings
    if not settings.LLM_API_KEY:
        return []

    # 去重（标题指纹）
    seen = set()
    uniq = []
    for item in good_news:
        fp = _news_fp(item)
        if fp in seen:
            continue
        seen.add(fp)
        uniq.append(item)
    if not uniq:
        return []

    # 30分钟缓存
    global _cache
    now = time.time()
    key = _cache_key()
    if _cache["data"] and now - _cache["ts"] < _CACHE_TTL and _cache["key"] == key:
        return _cache["data"]

    # ── v2.10.28（左总）：AI 预计算旁路（消息精读）—— 命中则不调 LLM ──
    from src.分析.核心.预计算 import get as _pre
    _dr = _pre("deep_read")
    if _dr:
        logger.info(f"消息精读：用预计算结果 {len(_dr)} 条（未调 LLM）")
        return _dr

    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix

    results: list[dict] = []
    persona = get_personalized_prefix()

    # 分批精读
    for i in range(0, len(uniq), _BATCH_SIZE):
        batch = uniq[i:i + _BATCH_SIZE]
        ctx_lines = []
        for idx, item in enumerate(batch):
            title = (item.title or "")[:100]
            content = (item.content or "")[:400]
            ctx_lines.append(f"{idx}. {title}\n   {content}")
        ctx = "\n\n".join(ctx_lines)

        try:
            result = await llm_client.chat_json(
                system_prompt=(
                    f"{persona}\n"
                    "你是消息精读官。对以下每条消息，读透它本身（不推股票），回答六个问题：\n"
                    "q1=改了啥（这条消息改变了什么，政策/价格/供需的具体变化）\n"
                    "q2=幅度（对产业/业绩的影响多大，尽量给数字或量级）\n"
                    "q4=周期（多久兑现、几天内发酵到股价）\n"
                    "q6=漏洞（最大风险、什么情况下逻辑被推翻）\n"
                    "landing=落地性（判断这是【首次新信息】还是【之前预告/传闻过的落地兑现】，"
                    "取值为 first首次 / landing落地兑现 / preview预告阶段 / routine例行公告）\n"
                    "  ⚠️ 判断依据（用户铁律，v2.7.89）：只能看【对外发布时间】——官网挂网 / 权威媒体首发见报 / "
                    "正式对外公布；**绝不允许用文件落款（成文）日期**。政策文件常「先成文、后发布」"
                    "（例：成文 9-04、9-08 晚间才对外发布），落款早于发布日 ≠ 旧闻；"
                    "对外发布在当日盘后(15:00后) → 判 first首次（0 定价）。\n"
                    "landing_note=落地性一句话说明\n"
                    "policy_level=政策级别（仅政策类消息填；非政策消息留空字符串）——\n"
                    "  national=国家级强政策（国务院/政治局/国常会/中央经济工作会议/降准降息/超长期特别国债/国家重大战略）\n"
                    "  ministry=部委/地方/行业性普通政策（商务部回应/工信部/某部委会议/行业性政策/地方政策）\n"
                    "\n"
                    "重点（用户强调）：落地性/过时检验要严格——纯消息判断（不需要股价）：\n"
                    "- 业绩正式公布/财报出炉 = 靴子落地 = 利好出尽 = landing落地兑现（除非大幅超预期）\n"
                    "- 利好已预告/传闻过 = 落地兑现 = landing落地兑现\n"
                    "- 利好预告（业绩预增预告/拟中标/拟增持）= 预期刚形成 = preview预告阶段，仍是利好\n"
                    "- 利空预告（预亏/拟减持）= 预期恶化 = landing落地兑现（应放弃）\n"
                    "- 利空落地（减持完成/处罚/立案）= landing落地兑现（应放弃）\n"
                    "- 利好首次披露 = first首次\n"
                    "\n"
                    "排除例行公告（无交易价值，标 landing=routine）：\n"
                    "- 董事会决议/监事会/股东大会/信息披露/公司章程 = 例行公告\n"
                    "- 季度报告/年度报告/半年报/年报摘要 = 例行公告\n"
                    "- 募集资金/现金管理/委托理财/提供担保/关联交易 = 例行公告\n"
                    "- 计提减值/资产减值/人事变动/更正公告/补充公告 = 例行公告\n"
                    "- 审计报告/法律意见书/独立财务顾问/承诺函 = 例行公告\n"
                    "- 收评/午评/早评/盘前必读/日报/周报/解盘 = 市场评论（非催化剂）\n"
                    "- 旧闻重发（之前已报道过的同一消息）= routine\n"
                    "\n"
                    "（【股价是否抢跑】这个判断不在这里做，留给下游定档层结合3日涨幅判断）\n"
                    "\n"
                    "输出 JSON：{\"items\":[{\"index\":消息编号,\"q1\":\"\",\"q2\":\"\",\"q4\":\"\","
                    "\"q6\":\"\",\"landing\":\"first/landing/preview/routine\",\"landing_note\":\"\",\"policy_level\":\"national/ministry/空\"}]}"
                ),
                user_prompt=f"消息列表（编号 0-{len(batch)-1}）：\n{ctx}",
                max_tokens=_READ_MAX_TOKENS,
                temperature=0,
            )

            got_idx: set = set()
            for r in (result.get("items") or []):
                try:
                    idx = int(str(r.get("index", "")).strip())
                except (TypeError, ValueError):
                    continue
                if 0 <= idx < len(batch):
                    item = batch[idx]
                    # v2.7.72/73：精读结果带消息档位（与消息看板 news_tier 同源算法），
                    # 供下游受益链透传，板块传导候选据此继承触发消息的档位。
                    # v2.7.73 政策消息再按强度分级：国家级强政策→S，部委普通政策→A。
                    _tags = getattr(item, "tags", None) or []
                    _nt = (getattr(item, "tier", "") or "").strip()
                    _is_policy = any(t == "cat:政策" for t in _tags) or _nt == "S"
                    if _is_policy:
                        _pl = str(r.get("policy_level", "")).strip()
                        _tier = "A" if _pl == "ministry" else "S"  # 未返回默认S，保守不误杀强政策
                    elif _nt == "A":
                        _tier = "A"
                    else:
                        _tier = "B"
                    results.append({
                        "code": getattr(item, "id", "") or "",
                        "title": (item.title or "")[:100],
                        "q1": str(r.get("q1", "")).strip(),
                        "q2": str(r.get("q2", "")).strip(),
                        "q4": str(r.get("q4", "")).strip(),
                        "q6": str(r.get("q6", "")).strip(),
                        "landing": str(r.get("landing", "")).strip() or "first",
                        "landing_note": str(r.get("landing_note", "")).strip(),
                        "tier": _tier,
                    })
                    got_idx.add(idx)

            # v2.7.93：本批缺失告警——此前 AI 未返回的条目被**静默丢弃**
            # （实测 2026-09-15 `40条→20条`、09-16 `29条→9条`，一直没人发现）。
            # 先只告警（不自动重试，避免额外烧钱）；若告警频发再加单条补跑。
            _miss = [j for j in range(len(batch)) if j not in got_idx]
            if _miss:
                logger.error(
                    f"消息精读缺失: 本批 {len(batch)} 条仅返回 {len(got_idx)} 条，缺 {len(_miss)} 条 → "
                    + str([(batch[j].title or "")[:24] for j in _miss])
                )
        except Exception as e:
            logger.warning(f"消息精读批次异常: {e}")

    if results:
        _cache["ts"] = now
        _cache["data"] = results
        _cache["key"] = key
        logger.info(f"消息精读: {len(uniq)}条 → 精读{len(results)}条")
        # v2.7.67 推断记录：边读边写"消息精读"结果（看板左边展示，用户可见）
        try:
            from src.工具.inference_log import append_inference
            rec_lines = []
            for d in results:
                _landing = {"first": "首次", "landing": "落地兑现", "preview": "预告阶段", "routine": "例行公告"}.get(d.get("landing", ""), d.get("landing", ""))
                rec_lines.append(
                    f"📖 {d.get('title','')[:60]} | {_landing}\n"
                    f"   改了啥:{d.get('q1','')[:50]} | 幅度:{d.get('q2','')[:50]}\n"
                    f"   周期:{d.get('q4','')[:40]} | 漏洞:{d.get('q6','')[:40]}"
                )
            if rec_lines:
                append_inference(f"消息精读（{len(rec_lines)}条）", rec_lines)
        except Exception:
            pass

    return results

