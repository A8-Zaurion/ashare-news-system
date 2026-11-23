# -*- coding: utf-8 -*-
"""选股策略参数读取 + 综合分计算（v2.8.0，2026-09-18）

参数全部集中在 `src/配置/选股策略.yaml` —— 用户明确"后面还要改"，**调参只改 yaml，不要改本文件**。
本文件只提供：读配置（带缓存+默认值兜底）、市值过滤判断、综合分计算（纯函数，可单测）。
"""
import os
import time
from typing import Optional

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATH = os.path.join(_ROOT, "src", "配置", "选股策略.yaml")

# 兜底默认值（yaml 缺失/损坏时用它，保证选股不中断）
# ⚠️ 必须与 选股策略.yaml 保持一致：兜底只数 v2.9.34（2026-09-22）由 10 → 0（不再兜底），
#    否则 yaml 读取失败时会把区间外的大市值票补回来，让市值过滤失效。
_DEFAULTS = {
    "市值": {"下限": 20, "上限": 100, "兜底只数": 0},
    # v2.10.62（2026-10-19）：业务正宗 / 有预期利好 权重归零（实测反向，详见 选股策略.yaml 注释）
    "排序权重": {"低位": 0.50, "业务正宗": 0.00, "有预期利好": 0.00, "小盘": 0.50},
    "低位": {"回撤窗口": 60, "起效阈值": 25, "满分回撤": 60},
    # v2.9.41（2026-09-24）：排雷两项修正（低位+A档豁免 / 全砍光兜底3只）
    "利空": {"剔除明确利空": True, "剔除潜在风险": True,
             "低位A档豁免": True, "豁免回撤下限": 25, "豁免档位": "A", "全砍光兜底只数": 3},
    # v2.9.44（2026-09-24 左总"固定数值先除筛"）：位置过滤**前移到初筛**，
    #   出口那道关闭（剔除高位=False）—— 避免同一规则出现在两处（重复机制）。
    # v2.9.52（2026-10-02 左总"看板票量放大、深筛放宽"）：门槛 25% → **10%**
    #   依据 `回测/分析_放宽深筛.py`（678 条/9 天）：票量 16.4 → 40.1/天（+144%），
    #   期望 +1.784% → +1.247%（−0.54pp）但 **t 值 4.17 → 5.01 反而更强**；
    #   模拟盘层仍有 32 只可选、胜率 65.6%。回滚：改回 25。
    "位置": {"初筛门槛": 10, "剔除高位": False, "回撤下限": 0},
    # v2.9.42（2026-09-24 左总）：初筛只做粗筛（排利空+市值），精挑交给《06》深筛
    "挑股": {"模式": "粗筛直通"},
    # v2.10.59（2026-10-17 清理）：`档位` 默认段已删除（档位制度取消，v2.10.37）→ 改为分数门槛
    "分数": {"最低分数": 0},
}

_cache = {"ts": 0.0, "data": None}
_TTL = 60


def get_strategy(force: bool = False) -> dict:
    """读策略配置（60 秒缓存）。读失败回退内置默认值并告警，不抛异常。"""
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["ts"] < _TTL:
        return _cache["data"]
    data = None
    try:
        import yaml
        with open(_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as e:
        logger.warning(f"选股策略配置读取失败，用默认值兜底: {type(e).__name__} {e}")
    if not isinstance(data, dict) or not data:
        data = {}
    # 逐段补默认值（yaml 少写一段也不至于 KeyError）
    for k, v in _DEFAULTS.items():
        if not isinstance(data.get(k), dict):
            data[k] = dict(v)
        else:
            for kk, vv in v.items():
                data[k].setdefault(kk, vv)
    _cache["ts"], _cache["data"] = now, data
    return data


def cap_ok(cap: float, cfg: Optional[dict] = None) -> bool:
    """流通市值（亿）是否落在 [下限, 上限] 内。cap<=0（取不到）时放行，避免误杀。"""
    if not cap or cap <= 0:
        return True
    c = (cfg or get_strategy()).get("市值", {})
    return float(c.get("下限", 20)) <= cap <= float(c.get("上限", 100))


def cap_distance(cap: float, cfg: Optional[dict] = None) -> float:
    """市值离区间的距离（0＝区间内；越小越接近）。用于硬过滤后的兜底补票。"""
    if not cap or cap <= 0:
        return 1e9
    c = (cfg or get_strategy()).get("市值", {})
    lo, hi = float(c.get("下限", 20)), float(c.get("上限", 100))
    if cap < lo:
        return lo - cap
    if cap > hi:
        return cap - hi
    return 0.0


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def score_of(drawdown: Optional[float], cap: float, biz_ok: Optional[int],
             has_catalyst: Optional[int], cfg: Optional[dict] = None) -> float:
    """算综合分（0-1 量纲，越大越优先）。

    - 低位：**阈值型** —— 回撤 < 起效阈值（默认25%）不给分，之后线性到满分回撤（默认60%）
      （回测：回撤 <25% 无区分度，≥25% 才明显变好）
    - 小盘：市值越接近下限越高（区间内线性）
    - 业务正宗 / 有预期利好：AI 判断的 0/1；缺值按中性 0.5 处理（不因 AI 漏判而误杀）
    """
    c = cfg or get_strategy()
    w = c.get("排序权重", {})
    low_cfg = c.get("低位", {})
    cap_cfg = c.get("市值", {})

    thr = float(low_cfg.get("起效阈值", 25))
    full = float(low_cfg.get("满分回撤", 60))
    f_low = 0.0
    if drawdown is not None and full > thr:
        f_low = _clamp((float(drawdown) - thr) / (full - thr))

    lo, hi = float(cap_cfg.get("下限", 20)), float(cap_cfg.get("上限", 100))
    f_small = _clamp((hi - cap) / (hi - lo)) if cap and hi > lo else 0.5

    f_biz = 0.5 if biz_ok is None else float(biz_ok)
    f_cat = 0.5 if has_catalyst is None else float(has_catalyst)

    parts = ((f_low, float(w.get("低位", 0.5))),
             (f_biz, float(w.get("业务正宗", 0.2))),
             (f_cat, float(w.get("有预期利好", 0.2))),
             (f_small, float(w.get("小盘", 0.1))))
    total_w = sum(p[1] for p in parts) or 1.0
    return round(sum(f * ww for f, ww in parts) / total_w, 4)


def should_drop_by_risk(no_risk: Optional[int], cfg: Optional[dict] = None) -> bool:
    """是否因「AI 判有潜在风险」被排雷剔除（当排雷用，不当排序用）。

    依据（1249 条回测）：有雷票 day3 均亏 −3.22%、亏超5%占比 10.8%，无雷仅 4.1% —— 尾部风险 2.6 倍。
    """
    if no_risk is None:
        return False                      # AI 没判出来 → 不误杀
    if not (cfg or get_strategy()).get("利空", {}).get("剔除潜在风险", True):
        return False
    return int(no_risk) == 0


def is_risk_exempt(pick: dict, cfg: Optional[dict] = None) -> bool:
    """已被判「有潜在风险」的票，是否**豁免**、不砍（v2.9.41，2026-09-24）。

    判据：**回撤 ≥ `利空.豁免回撤下限`(25%) 且 档位 == `利空.豁免档位`(A)** → 豁免。

    依据（36 天完整链路重跑 816 条 / 31 天，逐日模拟 6 套方案）：
      被判有风险里「dd≥25 且 A档」的 104 只 —— 第3日均 **+4.64%**、亏超5% 仅 **6.0%**，
      而留下的 dd≥25 组是 +2.86% / 10.3% → **这批既赚得多、风险还更小**，纯属误杀。
      加豁免后（方案 D）第3日超额 +0.436% → **+1.190%**、胜率 +3.3pp、亏超5% −1.1pp、0票天 2→0。

    ⚠️ 回撤取不到(None) 或档位取不到 → **不豁免**（保守：维持原判"砍"）。
    ⚠️ 档位字段取 `grade`（出口候选用 grade，见 stock_picker）。
    """
    c = (cfg or get_strategy()).get("利空", {})
    if not c.get("低位A档豁免", True):
        return False
    dd = pick.get("drawdown")
    if not isinstance(dd, (int, float)):
        return False                      # 取不到回撤 → 不豁免（保守）
    try:
        if float(dd) < float(c.get("豁免回撤下限", 25)):
            return False
    except (TypeError, ValueError):
        return False
    want = str(c.get("豁免档位", "A") or "A").upper()
    got = str(pick.get("grade") or pick.get("tier") or "").upper()
    return got == want


def is_high_position(drawdown: Optional[float], cfg: Optional[dict] = None) -> bool:
    """是否因「高位」被剔除（**出口用 · v2.9.44 起已关闭**）。

    ⚠️ 2026-09-24（v2.9.44）左总"固定数值先除筛"：位置过滤**前移到初筛**
      （`ai_penetration._ai_pick_sector_stocks`，配置 `位置.初筛门槛`，
       v2.9.52 起为 **10**；v2.9.44~51 为 25）。
      本函数所在的那道出口过滤由 `位置.剔除高位 = false` **关闭**，避免同一规则出现两处；
      代码与判定保留，改 true 即回滚。

    判据（仅当 `剔除高位=true` 时生效）：距 60 日高点回撤 **≤ `位置.回撤下限`** → 算高位 → 剔除。
      （含等号：下限设 0 时正好剔掉"正在 60 日最高点" dd=0 的那批。）
    ⚠️ drawdown 为 None（取不到）时**放行**（不误杀，与 cap_ok 同语义）。
    依据（1249 条候选 / 9 天）：dd=0（正在最高点）day3 −1.86%（仅 32.6% 上涨）；
      模拟盘层复测（75 笔）：dd<10% 组 −1.79%/胜率22.7% vs dd≥10% 组 −1.14%/35.8%。
    ⚠️ 2026-09-23 22:30 左总定"**只删最极端**"（不抢模拟盘的活）→ 阈值 10 → **0**。
    """
    c = (cfg or get_strategy()).get("位置", {})
    if not c.get("剔除高位", True):
        return False
    if drawdown is None:
        return False                      # 取不到回撤 → 放行，不误杀
    try:
        return float(drawdown) <= float(c.get("回撤下限", 0))
    except (TypeError, ValueError):
        return False
