"""
晚间复盘 — 每天20:00推送：今日推荐总结 + 历史胜率 + 改进方向。
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import Counter
from src.工具.http_client import curl_get_json
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
BEIJING_TZ = timezone(timedelta(hours=8))
PERF_PATH = Path(__file__).parent.parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"


def _load_perf() -> list:
    if not PERF_PATH.exists():
        return []
    try:
        data = json.loads(PERF_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        logger.error(f"performance.json 读取失败，返回空数据")
        return []


async def _get_current_prices(codes: list[str]) -> dict[str, dict]:
    """批量查实时价格。"""
    if not codes:
        return {}
    try:
        secids = ",".join(f"{'1' if c.startswith('6') else '0'}.{c}" for c in codes)
        data = await curl_get_json(
            f"https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&fields=f12,f14,f2,f3&secids={secids}",
            timeout=10, referer="https://www.eastmoney.com/",
        )
        result = {}
        for item in data.get("data", {}).get("diff", []):
            result[item["f12"]] = {
                "name": item.get("f14", ""),
                "price": item.get("f2", 0) or 0,
                "pct": item.get("f3", 0) or 0,
            }
        return result
    except Exception as e:
        logger.warning(f"Evening price check failed: {e}")
        return {}


async def generate_evening_review() -> str:
    """生成晚间复盘报告。"""
    perf = _load_perf()
    now = datetime.now(BEIJING_TZ)
    today_str = now.strftime("%Y-%m-%d")

    # ── 1. 今日推荐 ──
    today_picks = [r for r in perf if r.get("date") == today_str]
    settled = [r for r in perf if r.get("result") is not None]

    lines = ["## 🌙 晚间复盘", "", f"**{today_str}**", ""]

    # ── 今日推送了什么 ──
    lines.append("### 📤 今日微信推荐")
    if not today_picks:
        lines.append("今日无推荐 — 狙击手模式：没好机会就不推")
    else:
        # 按来源分组
        by_source: dict[str, list] = {}
        for p in today_picks:
            src = p.get("source", "未知")
            if src not in by_source:
                by_source[src] = []
            by_source[src].append(p)

        for src, picks in by_source.items():
            lines.append(f"**{src}** ({len(picks)}只)")
            for p in picks:
                lines.append(f"  · {p.get('name','')}({p['code']}) @ {p.get('price',0):.2f}")

        # 查今日涨跌
        codes = list({p["code"] for p in today_picks})
        prices = await _get_current_prices(codes)
        lines.append("")
        lines.append("**今日涨跌**:")
        up = 0
        down = 0
        for p in today_picks:
            code = p["code"]
            pinfo = prices.get(code, {})
            current_pct = pinfo.get("pct", 0)
            change = ((pinfo.get("price", 0) - p.get("price", 0)) / p.get("price", 1) * 100) if p.get("price", 0) > 0 else 0
            sign = "+" if change >= 0 else ""
            arrow = "📈" if change > 0 else ("📉" if change < 0 else "➡️")
            lines.append(f"  {arrow} {p.get('name',code)}({code}) {sign}{change:.1f}% (日涨跌{current_pct:+.1f}%)")
            if change > 0:
                up += 1
            elif change < 0:
                down += 1
        if today_picks:
            day_rate = up / len(today_picks) * 100 if today_picks else 0
            lines.append(f"  今日命中率: {up}/{len(today_picks)} = {day_rate:.0f}%")

    lines.append("")

    # ── 2. 历史胜率 ──
    lines.append("### 📊 历史战绩")
    total = len(perf)
    settled_count = len(settled)
    if settled:
        wins = sum(1 for r in settled if r["result"] == "win")
        ties = sum(1 for r in settled if r["result"] == "tie")
        losses = sum(1 for r in settled if r["result"] == "loss")
        win_rate = wins / settled_count * 100

        avg_d1 = sum(r.get("day1_return") or 0 for r in settled) / settled_count
        # v2.7.92：day3 会因"T+2 未到"而为 None —— 只对已算出的求平均，别把未结算的当 0
        _d3 = [r["day3_return"] for r in settled if r.get("day3_return") is not None]
        avg_d3 = (sum(_d3) / len(_d3)) if _d3 else 0

        lines.append(f"总推荐: {total} | 已结算: {settled_count} | 待结算: {total - settled_count}")
        lines.append(f"胜率: {wins}/{settled_count} = {win_rate:.1f}% (平{ties} | 亏{losses})")
        lines.append(f"平均1日收益: {avg_d1:+.1f}% | 平均3日收益: {avg_d3:+.1f}%")

        # 按来源统计
        lines.append("")
        lines.append("**按推荐来源**:")
        src_stats: dict[str, dict] = {}
        for r in settled:
            s = r.get("source", "未知")
            if s not in src_stats:
                src_stats[s] = {"t": 0, "w": 0, "returns": []}
            src_stats[s]["t"] += 1
            if r["result"] == "win":
                src_stats[s]["w"] += 1
            src_stats[s]["returns"].append(r.get("day1_return") or 0)
        for s, stats in sorted(src_stats.items(), key=lambda x: x[1]["w"]/max(x[1]["t"],1), reverse=True):
            rate = stats["w"] / stats["t"] * 100 if stats["t"] > 0 else 0
            avg_r = sum(stats["returns"]) / len(stats["returns"]) if stats["returns"] else 0
            icon = "🟢" if rate >= 70 else ("🟡" if rate >= 50 else "🔴")
            lines.append(f"  {icon} {s}: {stats['w']}/{stats['t']} = {rate:.0f}% | 均收益{avg_r:+.1f}%")

        # 按时段统计
        lines.append("")
        lines.append("**按时段**:")
        window_map = {
            "竞价": "竞价(9:15-9:25)", "早盘": "早盘(9:30-10:30)",
            "盘中": "盘中(10:30-14:30)", "尾盘": "尾盘(14:30-15:00)", "盘后": "盘后",
        }
        win_stats: dict[str, dict] = {}
        for r in settled:
            w = r.get("entry_window") or "未知"
            if w not in win_stats:
                win_stats[w] = {"t": 0, "w": 0, "returns": []}
            win_stats[w]["t"] += 1
            if r["result"] == "win":
                win_stats[w]["w"] += 1
            # v2.7.92：只统计已算出的 day3（None = T+2 未到），避免当 0 拉低均涨幅
            if r.get("day3_return") is not None:
                win_stats[w]["returns"].append(r["day3_return"])
        for w in ["竞价", "早盘", "盘中", "尾盘", "盘后"]:
            if w in win_stats:
                s = win_stats[w]
                rate = s["w"] / s["t"] * 100 if s["t"] > 0 else 0
                avg_r = sum(s["returns"]) / len(s["returns"]) if s["returns"] else 0
                label = window_map.get(w, w)
                lines.append(f"  {label}: {s['w']}/{s['t']} = {rate:.0f}% | 均{avg_r:+.1f}%")

        # 按分级统计
        tier_stats: dict[str, dict] = {}
        for r in settled:
            t = r.get("tier") or "未分级"
            if t not in tier_stats:
                tier_stats[t] = {"t": 0, "w": 0, "returns": []}
            tier_stats[t]["t"] += 1
            if r["result"] == "win":
                tier_stats[t]["w"] += 1
            # v2.7.92：同上，跳过未算出的 day3
            if r.get("day3_return") is not None:
                tier_stats[t]["returns"].append(r["day3_return"])
        if tier_stats:
            lines.append("")
            lines.append("**按分级**:")
            for t in ["S", "A", "B", "未分级"]:
                if t in tier_stats:
                    s = tier_stats[t]
                    rate = s["w"] / s["t"] * 100 if s["t"] > 0 else 0
                    avg_r = sum(s["returns"]) / len(s["returns"]) if s["returns"] else 0
                    icon = "🟢" if rate >= 70 else ("🟡" if rate >= 50 else "🔴")
                    lines.append(f"  {icon} {t}级: {s['w']}/{s['t']} = {rate:.0f}% | 均{avg_r:+.1f}%")
    else:
        lines.append("暂无结算数据（需3天后）")

    lines.append("")

    # ── 4. 自动优化 ──
    lines.append("### 🤖 自动优化")
    try:
        from src.调度.复盘.auto_optimize import check_and_optimize, get_optimization_status

        # 转换 win_stats 格式给优化引擎
        opt_stats = {}
        for w, s in win_stats.items():
            label = window_map.get(w, w)
            opt_stats[label] = {"total": s["t"], "wins": s["w"], "returns": s.get("returns", [])}

        actions = check_and_optimize(opt_stats)
        if actions:
            for a in actions:
                lines.append(f"- {a}")
        else:
            # 没有触发新的优化动作，显示当前状态
            status_lines = get_optimization_status().split("\n")
            for sl in status_lines[:1]:  # 只显示第一行摘要
                lines.append(f"- {sl}")
    except Exception as e:
        logger.warning(f"Auto-optimize failed: {e}")
        lines.append("- 自动优化引擎暂时不可用")

    lines.append("")

    # ── 4. 改进方向 ──
    lines.append("### 🔧 改进建议")
    suggestions = []

    if settled and len(settled) >= 5:
        # 分析哪个来源胜率最低
        worst_src = min(src_stats, key=lambda k: src_stats[k]["w"] / max(src_stats[k]["t"], 1))
        worst_rate = src_stats[worst_src]["w"] / src_stats[worst_src]["t"] * 100 if src_stats[worst_src]["t"] > 0 else 0
        best_src = max(src_stats, key=lambda k: src_stats[k]["w"] / max(src_stats[k]["t"], 1))
        best_rate = src_stats[best_src]["w"] / src_stats[best_src]["t"] * 100 if src_stats[best_src]["t"] > 0 else 0

        if worst_rate < 40:
            suggestions.append(
                f"⚠️ **{worst_src}** 胜率仅{worst_rate:.0f}%，建议提高该路径的推送门槛"
                f"（当前要求可提高AI审核门槛或增加穿透深度检查）"
            )
        if best_rate >= 70:
            suggestions.append(
                f"💪 **{best_src}** 胜率{best_rate:.0f}%，是你最可靠的信号源。"
                f"该路径的筛选标准可复制到其他路径"
            )

        # 连败预警
        sorted_by_date = sorted(settled, key=lambda x: x.get("date", ""))
        recent_5 = sorted_by_date[-5:]
        recent_wins = sum(1 for r in recent_5 if r["result"] == "win")
        if recent_wins <= 1:
            suggestions.append(
                f"🚨 **连败预警**: 最近5推仅赢{recent_wins}次。建议：缩小仓位至0.5-1成、"
                f"只做最强信号、等3源以上确认再出手"
            )

        # 时段建议
        if win_stats:
            worst_win = min(win_stats, key=lambda k: win_stats[k]["w"] / max(win_stats[k]["t"], 1))
            best_win = max(win_stats, key=lambda k: win_stats[k]["w"] / max(win_stats[k]["t"], 1))
            wr = win_stats[worst_win]["w"] / win_stats[worst_win]["t"] * 100 if win_stats[worst_win]["t"] > 0 else 0
            br = win_stats[best_win]["w"] / win_stats[best_win]["t"] * 100 if win_stats[best_win]["t"] > 0 else 0
            if wr < 40:
                wlabel = window_map.get(worst_win, worst_win)
                blabel = window_map.get(best_win, best_win)
                suggestions.append(
                    f"⏰ **时段优化**: {wlabel}胜率{wr:.0f}% → 建议该时段只观察不操作。"
                    f"重点做{blabel}(胜率{br:.0f}%)"
                )

        # 大盘环境
        try:
            from src.分析.核心.personalized import _get_market_regime
            regime = _get_market_regime()
            if "偏弱" in regime and win_rate < 60:
                suggestions.append("📉 近期市场偏弱+胜率不高 → 建议降低交易频率，只做最强信号")
        except Exception:
            pass

    if not suggestions:
        suggestions.append("数据不足，继续积累。每3笔结算自动刷新分析。")
        suggestions.append("当前规则已较保守（AI终审+周五不买），继续观察。")

    for s in suggestions:
        lines.append(f"- {s}")

    lines.append("")
    # ── 周五附加：消息源可信度 ──
    if now.weekday() == 4:  # 周五
        try:
            from src.调度.复盘.source_credibility import get_credibility_report
            cred = await get_credibility_report()
            if cred:
                lines.append("")
                lines.append("### 📊 消息源可信度(周报)")
                lines.append(cred[:500])
        except Exception:
            pass

    lines.append("---")
    lines.append(f"⏰ {now.strftime('%H:%M')} 自动生成 | 数据来源: 系统推荐追踪")

    return "\n".join(lines)


async def _get_ai_improvement() -> str:
    """AI改进方向分析，供15:30收盘战报使用。"""
    import json
    from pathlib import Path
    perf_path = Path(__file__).parent.parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"
    if not perf_path.exists():
        return ""

    data = json.loads(perf_path.read_text(encoding="utf-8")) or []
    settled = [r for r in data if r.get("result") is not None]
    if len(settled) < 3:
        return ""

    wins = sum(1 for r in settled if r["result"] == "win")
    losses = sum(1 for r in settled if r["result"] == "loss")
    rate = wins / len(settled) * 100

    lines = ["## 🤖 AI改进方向", ""]

    # 1. 亏损分析
    loss_records = [r for r in settled if r["result"] == "loss"]
    if loss_records:
        # v2.10.20（2026-10-08）：板块已统一（全 A 股走同一通道，仅排除北交）→ 不再按板块归因
        board_losses = [r for r in loss_records if r["code"].startswith(("8", "4"))]
        logic_losses = [r for r in loss_records if r["code"] not in [x["code"] for x in board_losses]]
        if board_losses:
            lines.append(f"⚠️ 板块过滤异常: {len(board_losses)}只亏损来自北交所（本该被排除，请检查过滤规则）")
        if logic_losses:
            lines.append(f"🔍 推断逻辑问题: {len(logic_losses)}只亏损，需检查推断链是否合理")

    # 2. 时段趋势
    window_stats = {}
    for r in settled:
        w = r.get("entry_window", "未知")
        if w not in window_stats:
            window_stats[w] = {"t": 0, "w": 0}
        window_stats[w]["t"] += 1
        if r["result"] == "win":
            window_stats[w]["w"] += 1

    for w, s in sorted(window_stats.items(), key=lambda x: x[1]["w"]/max(x[1]["t"],1)):
        wr = s["w"] / s["t"] * 100 if s["t"] > 0 else 0
        if s["t"] >= 3:
            if wr < 40:
                lines.append(f"📉 {w}胜率{wr:.0f}% → 建议该时段只观察不操作")
            elif wr > 70:
                lines.append(f"📈 {w}胜率{wr:.0f}% → 该时段为重点操作窗口")

    # 3. 分级趋势
    tier_stats = {}
    for r in settled:
        t = r.get("tier") or "未分级"
        if t not in tier_stats:
            tier_stats[t] = {"t": 0, "w": 0}
        tier_stats[t]["t"] += 1
        if r["result"] == "win":
            tier_stats[t]["w"] += 1
    for t, s in tier_stats.items():
        tr = s["w"] / s["t"] * 100 if s["t"] > 0 else 0
        if s["t"] >= 3:
            if tr < 40:
                lines.append(f"📉 {t}级推荐胜率{tr:.0f}% → 提高该级别准入门槛")
            elif tr > 70:
                lines.append(f"📈 {t}级推荐胜率{tr:.0f}% → 该级别信号可信度高")

    # 4. 连败/连胜预警
    recent = settled[-5:]
    recent_wins = sum(1 for r in recent if r["result"] == "win")
    if recent_wins <= 1 and len(recent) >= 3:
        lines.append(f"🚨 最近5推仅赢{recent_wins}次 → 明天更保守：缩小仓位、提高确认门槛")
    elif recent_wins >= 4:
        lines.append(f"🔥 最近5推赢{recent_wins}次 → 可适度积极")

    # 5. 市场环境
    try:
        from src.分析.核心.personalized import _get_market_regime
        regime = _get_market_regime()
        if regime:
            lines.append(regime)
    except Exception:
        pass

    if len(lines) <= 2:
        return ""
    return "\n".join(lines)


async def push_evening_review() -> bool:
    """推送晚间复盘到微信。"""
    try:
        review = await generate_evening_review()
        import sys; sys.path.insert(0, r"C:\Users\44924\Desktop\hello\微信推送")
        from 推送控制器 import push_evening_review
        return await push_evening_review(review)
    except Exception as e:
        logger.error(f"Evening review failed: {e}")
        return False
