"""
自动优化引擎 — 跑一段时间后自动识别低胜率时段/来源，降级或禁用。
"""
import json
from pathlib import Path
from src.工具.logging_config import get_logger

logger = get_logger(__name__)

CONFIG_PATH = Path(__file__).parent.parent.parent.parent / "config" / "auto_optimize.json"

# 默认配置
DEFAULT_CONFIG = {
    "min_samples": 10,           # 至少10笔才做判断
    "disable_threshold": 0.30,   # 胜率<30% → 禁用该时段推送
    "downgrade_threshold": 0.45, # 胜率<45% → 降级（只观察不推买入）
    "disabled_windows": [],      # 已禁用的时段: ["早盘确认", "午盘扫描", ...]
    "downgraded_windows": [],    # 已降级的时段
    "window_stats": {},          # 各时段统计（自动更新）
    "last_check": None,          # 上次检查时间
}


def _load() -> dict:
    if not CONFIG_PATH.exists():
        return dict(DEFAULT_CONFIG)
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    # 合并默认值
    for k, v in DEFAULT_CONFIG.items():
        if k not in data:
            data[k] = v
    return data


def _save(data: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_window_status(window: str) -> str:
    """查询某个时段的状态: 'active' | 'downgraded' | 'disabled'"""
    cfg = _load()
    if window in cfg.get("disabled_windows", []):
        return "disabled"
    if window in cfg.get("downgraded_windows", []):
        return "downgraded"
    return "active"


def should_push(window: str) -> bool:
    """该时段是否应该推送买入推荐？"""
    status = get_window_status(window)
    return status == "active"


def should_push_downgraded(window: str) -> bool:
    """降级模式：可以推但不推买入建议，只推'观察'。"""
    return get_window_status(window) == "downgraded"


def update_window_stats(window: str, total: int, wins: int) -> None:
    """更新时段统计数据。"""
    cfg = _load()
    if "window_stats" not in cfg:
        cfg["window_stats"] = {}
    cfg["window_stats"][window] = {"total": total, "wins": wins}
    _save(cfg)


def check_and_optimize(window_stats: dict[str, dict]) -> list[str]:
    """根据历史数据自动优化：降级或禁用低胜率时段。

    Args:
        window_stats: {window_name: {"total": int, "wins": int, "returns": list}}

    Returns:
        本次优化采取的行动列表（用于报告）
    """
    cfg = _load()
    min_samples = cfg.get("min_samples", 10)
    disable_threshold = cfg.get("disable_threshold", 0.30)
    downgrade_threshold = cfg.get("downgrade_threshold", 0.45)

    actions = []

    for window, stats in window_stats.items():
        total = stats.get("total", 0)
        wins = stats.get("wins", 0)
        if total < min_samples:
            continue  # 样本不够，不做判断

        win_rate = wins / total if total > 0 else 0

        # 更新统计
        update_window_stats(window, total, wins)

        current_status = get_window_status(window)

        if win_rate < disable_threshold and current_status != "disabled":
            cfg["disabled_windows"].append(window)
            if window in cfg.get("downgraded_windows", []):
                cfg["downgraded_windows"].remove(window)
            actions.append(f"🚫 **{window}** 已禁用：{total}笔胜率仅{win_rate:.0f}%，低于{disable_threshold:.0%}阈值。不再推送买入建议。")

        elif win_rate < downgrade_threshold and current_status == "active":
            cfg["downgraded_windows"].append(window)
            actions.append(f"⚠️ **{window}** 已降级：{total}笔胜率{win_rate:.0f}%，低于{downgrade_threshold:.0%}阈值。改为只观察不买入。")

        elif win_rate >= downgrade_threshold and current_status in ("downgraded", "disabled"):
            # 胜率回升，恢复
            if window in cfg.get("disabled_windows", []):
                cfg["disabled_windows"].remove(window)
            if window in cfg.get("downgraded_windows", []):
                cfg["downgraded_windows"].remove(window)
            actions.append(f"✅ **{window}** 已恢复：胜率回升至{win_rate:.0f}%，恢复正常推送。")

    from datetime import datetime, timezone, timedelta
    cfg["last_check"] = datetime.now(timezone(timedelta(hours=8))).isoformat()
    _save(cfg)

    if not actions:
        # 所有时段都表现正常
        pass

    return actions


def get_optimization_status() -> str:
    """获取当前自动优化状态摘要。"""
    cfg = _load()
    disabled = cfg.get("disabled_windows", [])
    downgraded = cfg.get("downgraded_windows", [])
    window_stats = cfg.get("window_stats", {})
    last_check = cfg.get("last_check", "从未")

    lines = []
    if disabled:
        lines.append(f"🚫 已禁用: {', '.join(disabled)}")
    if downgraded:
        lines.append(f"⚠️ 已降级: {', '.join(downgraded)}")
    if not disabled and not downgraded:
        lines.append("✅ 所有时段正常运行")
    lines.append(f"上次检查: {last_check}")

    if window_stats:
        for w, s in sorted(window_stats.items(), key=lambda x: x[1].get("wins", 0) / max(x[1].get("total", 1), 1)):
            rate = s["wins"] / s["total"] * 100 if s["total"] > 0 else 0
            lines.append(f"  {w}: {s['wins']}/{s['total']} = {rate:.0f}%")

    return "\n".join(lines)
