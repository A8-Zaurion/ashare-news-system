# -*- coding: utf-8 -*-
"""交易日判断（v2.9.46）—— 后端统一入口

背景（2026-09-25 左总）：中秋节（周五）系统照跑全流程 —— 刷 K线501 报错、
模拟盘每分钟推微信、休市日推送"早盘扫描"。根因：**调度层只判断周末（weekday>=5），
不判断法定节假日**，而看板前端早有交易日历 → 前后端两套逻辑不一致。

本模块把日历判断收敛成唯一入口，供 orchestrator / 模拟盘 复用。

设计原则（保守，宁可不跳过，也不误杀交易日）：
  · 周末 → 休市
  · 在 `配置/trading_calendar.json` 的 holidays 里 → 休市
  · **日历文件缺失/解析失败 → 当作交易日**（保持旧行为，绝不因为读不到日历就不选股）
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

BEIJING_TZ = timezone(timedelta(hours=8))
_CAL_FILE = Path(__file__).resolve().parent.parent / "配置" / "trading_calendar.json"

_holidays: set[str] | None = None
_cal_loaded = False


def _load_holidays() -> set[str]:
    """加载休市日历（进程内缓存一次）。失败返回空集合（= 不因日历问题跳过）。"""
    global _holidays, _cal_loaded
    if _cal_loaded:
        return _holidays or set()
    out: set[str] = set()
    try:
        if _CAL_FILE.exists():
            cal = json.loads(_CAL_FILE.read_text(encoding="utf-8"))
            for dates in (cal.get("holidays") or {}).values():
                for d in dates or []:
                    out.add(str(d))
    except Exception:
        out = set()
    _holidays = out
    _cal_loaded = True
    return out


def is_holiday(dt: datetime | None = None) -> bool:
    """是否【法定节假日】（只看日历，不看周末）。"""
    d = (dt or datetime.now(BEIJING_TZ)).strftime("%Y-%m-%d")
    return d in _load_holidays()


def is_trading_day(dt: datetime | None = None) -> bool:
    """是否 A 股交易日：非周末 且 不在休市日历里。

    ⚠️ 日历读不到时返回 True（按旧行为继续），避免"日历坏了导致不选股"。
    """
    t = dt or datetime.now(BEIJING_TZ)
    if t.weekday() >= 5:
        return False
    return not is_holiday(t)


def trading_day_reason(dt: datetime | None = None) -> str:
    """给日志用的说明：交易日 / 周末 / 节假日:日期。"""
    t = dt or datetime.now(BEIJING_TZ)
    if t.weekday() >= 5:
        return "周末"
    if is_holiday(t):
        return f"节假日({t.strftime('%Y-%m-%d')})"
    return "交易日"


def prev_trading_day(dt: datetime | None = None, max_back: int = 15) -> datetime:
    """上一个交易日（往前回溯，跳过周末与节假日）。"""
    t = (dt or datetime.now(BEIJING_TZ)) - timedelta(days=1)
    for _ in range(max_back):
        if is_trading_day(t):
            return t
        t -= timedelta(days=1)
    return t
