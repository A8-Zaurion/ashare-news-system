"""
盘中机会 — 交易时段每5分钟扫描新闻，推送可买入股票。
规则：消息驱动 + 正面情绪 + 未涨停 + AI单点穿透验证
"""

import time
from datetime import datetime, timezone, timedelta
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))

# ── 去重缓存：同一批股票10分钟内不重复推微信 ──
_last_push: dict = {"time": 0, "codes": frozenset()}


async def push_intraday_picks() -> bool:
    """推送盘中机会到微信 — SAB三档格式，与看板一致。"""
    # ── 第一关：必须在交易时段 ──
    from src.工具.shared import is_trading_time
    if not is_trading_time():
        return False

    # 自动优化检查
    from src.调度.复盘.auto_optimize import should_push
    if not should_push("盘中"):
        return False

    # ── 使用共享选股评分引擎（与浏览器看板完全一致）──
    from src.分析.核心.stock_picker import get_picks_verified
    picks = await get_picks_verified(hours=1, limit=20)
    if not picks:
        return False

    # ── P7轨迹检查：3日涨幅>15%直接剔除（v2.7.54，取消降档）──
    s_codes = [p["code"] for p in picks if p["grade"] == "S"]
    if s_codes:
        try:
            from src.分析.质控.signal_quality import check_price_trajectory
            traj_results = await check_price_trajectory(s_codes)
            removed = set()
            for p in picks:
                code = p["code"]
                if p["grade"] == "S":
                    traj = traj_results.get(code, {})
                    if not traj.get("passed", True):
                        logger.info(
                            f"P7轨迹剔除S级: {code} {p.get('name','')} "
                            f"近3日{traj.get('pct_3d',0):+.1f}% 超15%直接拦截"
                        )
                        removed.add(code)
            picks = [p for p in picks if p["code"] not in removed]
        except Exception as _traj_e:
            logger.warning(f"P7轨迹检查异常，跳过: {_traj_e}")

    # ── 全部股票立即记录到今日追踪，一条不漏 ──
    try:
        from src.调度.复盘.performance_tracker import record_pick
        for p in picks:
            await record_pick(
                p["code"], p.get("name", p["code"]),
                "盘中机会", p.get("price", 0),
                prev_close=p.get("prev_close", 0), tier=p["grade"],
                entry_window="盘中",
                # v2.7.92：补记归因字段
                sector=p.get("conduction_sector", "") or "",
                score=p.get("ai_score") or 0,
            )
    except Exception as e:
        logger.warning(f"记录推荐失败（该票不进胜率统计）：{type(e).__name__}: {e}")

    # ── 去重：有新股票就推，同批最少隔3分钟 ──
    global _last_push
    now_ts = time.time()
    current_codes = frozenset(p['code'] for p in picks)
    new_codes = current_codes - _last_push.get("codes", frozenset())
    # 有新股票出现 → 立即推
    if new_codes:
        logger.info(f"盘中新股票出现，立即推送: {sorted(new_codes)}")
    elif current_codes == _last_push.get("codes", frozenset()) and (now_ts - _last_push.get("time", 0)) < 180:
        logger.info(f"盘中机会去重跳过微信推送，已记录{len(picks)}只: {sorted(current_codes)}")
        return False
    _last_push = {"time": now_ts, "codes": current_codes}

    try:
        # ── AI终审：验证每条推荐并补充理由 ──
        stock_ctx = ""
        for i, p in enumerate(picks[:8], 1):
            name = p.get("name", "")
            display = f"{name}({p['code']})" if name else p['code']
            titles = "；".join(p.get("titles", [])[:2])
            stock_ctx += f"\n{i}. {display} [{p['grade']}级·评分{p['score']}]\n   {titles}\n"

        ai_reasons: dict[str, str] = {}
        try:
            from src.分析.核心.llm_client import llm_client
            from src.配置.settings import settings
            if settings.LLM_API_KEY:
                from src.分析.核心.personalized import get_personalized_prefix
                persona = get_personalized_prefix()
                result = await llm_client.chat_json(
                    system_prompt=(
                        f"{persona}\n"
                        "这些股票已通过系统选股评分筛选。你需要做终审：\n"
                        "1. 验证每条推荐的逻辑是否直接利好该股（不是行业普涨）\n"
                        "2. 排除已涨停/已大涨不能追的\n"
                        "3. 给通过的股票写一句买入理由\n"
                        "4. 宁缺毋滥——不确定就说不推荐\n"
                        "JSON: {{\"picks\":[{{\"code\":\"代码\",\"reason\":\"一句话理由\"}}],\"skip\":[\"代码\"],\"note\":\"一句话点评\"}}"
                    ),
                    user_prompt=f"候选股票:\n{stock_ctx}\n请逐一终审。",
                    max_tokens=600,
                )
                for p in (result.get("picks") or []):
                    if p.get("code") and p.get("reason"):
                        ai_reasons[p["code"]] = p["reason"]
                skip_codes = set(result.get("skip") or [])
        except Exception:
            skip_codes = set()

        # ── 按SAB三档分组 ──
        tiers: dict[str, list] = {"S": [], "A": [], "B": []}
        for p in picks:
            code = p["code"]
            if code in skip_codes:
                continue
            # 必须有AI确认才推（AI不可用时全部通过）
            if ai_reasons and code not in ai_reasons:
                continue
            grade = p["grade"]
            if grade in tiers:
                tiers[grade].append(p)

        # ── 构建推送 ──
        lines = ["## 🎯 盘中机会", ""]
        has_any = False

        for grade, label, emoji in [("S", "S级·强烈推荐", "🟠"), ("A", "A级·可关注", "🟡"), ("B", "B级·观察", "🟢")]:
            stock_list = tiers.get(grade, [])
            if not stock_list:
                continue
            has_any = True
            lines.append(f"### {emoji} {label}")
            for p in stock_list[:10]:
                code = p["code"]
                name = p.get("name", "")
                display = f"{name}({code})" if name else code
                reason = ai_reasons.get(code, "")
                sign = "+" if p.get("pct", 0) >= 0 else ""
                srcs = " · ".join(p.get("sources", [])[:3])
                lines.append(f"**{display}** | {sign}{p.get('pct',0):.1f}% | {srcs}")
                if reason:
                    lines.append(f"   💡 {reason}")
                for t in p.get("titles", [])[:1]:
                    lines.append(f"   📰 {t}")
                lines.append(f"   📈 止损3% · 🎯 止盈8-10% · 📅 1-3天")
            lines.append("")

        if not has_any:
            return False

        friday = "\n⚠️ 周五不建议买入，只跟踪观察 · " if datetime.now(BEIJING_TZ).weekday() == 4 else ""
        lines.append(f"---\n{friday}⚠️ 仅供参考 · 选股评分与看板一致")

        import sys; sys.path.insert(0, r"C:\Users\44924\Desktop\hello\微信推送")
        from 推送控制器 import push_intraday_picks
        ok = await push_intraday_picks(lines)
        return ok
    except Exception as e:
        logger.error(f"Intraday push failed: {e}")
        return False
