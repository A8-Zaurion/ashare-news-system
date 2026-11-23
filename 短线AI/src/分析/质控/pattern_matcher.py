"""
个性化模式匹配 — 从历史交易中提取你的专属盈利模式，AI选股时匹配。
"""
import json
from collections import Counter
from pathlib import Path
from src.工具.logging_config import get_logger

logger = get_logger(__name__)
PERF_PATH = Path(__file__).parent.parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"


def get_personalized_patterns() -> str:
    """分析你的历史交易，提取盈利模式，生成个性化选股提示。"""
    try:
        if not PERF_PATH.exists():
            return ""
        data = json.loads(PERF_PATH.read_text(encoding="utf-8")) or []
        settled = [r for r in data if r.get("result") is not None]
        if len(settled) < 3:
            return "【学习阶段】系统新建，历史数据不足3笔，以当前信号强度为准。每积累3笔结算自动刷新模式。"

        stage = f"【学习阶段】已积累{len(settled)}笔，每3笔刷新。当前模式："

        # 1. 最佳买入时段
        window_stats = {}
        for r in settled:
            w = r.get("tier", "未知")
            if w not in window_stats:
                window_stats[w] = {"t": 0, "w": 0, "returns": []}
            window_stats[w]["t"] += 1
            if r["result"] == "win":
                window_stats[w]["w"] += 1
            window_stats[w]["returns"].append(r.get("day1_return") or 0)

        best_window = max(window_stats, key=lambda k: window_stats[k]["w"] / max(window_stats[k]["t"], 1))
        best_win_rate = window_stats[best_window]["w"] / window_stats[best_window]["t"] * 100

        # 2. 胜率最高的股票代码
        stock_stats = {}
        for r in settled:
            c = r.get("code", "")
            if c not in stock_stats:
                stock_stats[c] = {"t": 0, "w": 0}
            stock_stats[c]["t"] += 1
            if r["result"] == "win":
                stock_stats[c]["w"] += 1
        hot_stocks = sorted(stock_stats.items(), key=lambda x: x[1]["w"] / max(x[1]["t"], 1), reverse=True)
        top_stocks = [f"{c}({s['w']}/{s['t']}赢)" for c, s in hot_stocks[:3] if s["t"] >= 2 and s["w"] / s["t"] >= 0.5]

        # 3. 连赢/连输态势
        recent = settled[-5:]
        recent_wins = sum(1 for r in recent if r["result"] == "win")
        mood = ""
        if recent_wins >= 4:
            mood = "🔥 手气正旺，可适度积极（但仍守仓位纪律）"
        elif recent_wins <= 1:
            mood = "⚠️ 近期信号偏弱，提高选股门槛：必须逻辑穿透+放量+未涨停，缺一不可"

        # 4. 你的专属盈利模式总结
        pattern = (
            f"\n{stage}\n"
            f"最强时段：{best_window}(胜率{best_win_rate:.0f}%) — 优先在此窗口操作\n"
        )
        if top_stocks:
            pattern += f"历史胜率最高的个股：{', '.join(top_stocks)} — 同股再次出现信号可优先考虑\n"
        if mood:
            pattern += f"{mood}\n"
        pattern += "选股原则：匹配你的历史盈利模式（同时段+同类型+同确认强度）> 全新未验证模式"

        return pattern
    except Exception as e:
        logger.error(f"Pattern analysis failed: {e}")
        return ""
