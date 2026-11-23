# -*- coding: utf-8 -*-
"""AI 预计算旁路（v2.10.28，2026-10-10 左总定）。

【背景】
左总："早盘推票整一个流程（精读/初筛…全在早盘）交给你；盘后的微信推送/复盘/胜率交给 DeepSeek，
那个量很低很低的。"
早盘链路的 AI 调用（初筛 / 精读 / 受益链 / 挑股 / 六问定档 / 板块打分）每天约 40~50 次，
是 token 花销的绝对大头；盘后那几处调用量很低。

【做法：文件交换】
  1. 早盘前，由 WorkBuddy 读窗口消息 → 完成全部 AI 判断 → 写
     `src/配置/.ai_precomputed.json`
  2. 各 AI 环节开头调 `get("<字段>")`：拿到结果就**直接用、不调 LLM**
  3. 拿不到 → **一律回退原逻辑调 LLM**

【🔑 三条铁律】
  ① **最坏 = 没改**：文件缺失 / 日期不符 / `enabled=false` / 字段为空 → 全部回退 DeepSeek，
     绝不产出"空结果"（那会让当天 0 票）。
  ② **只读不写**：本模块不写任何文件；任何异常静默返回 None。
  ③ **日期必须匹配今天**：防止拿昨天的预计算去跑今天的选股。

【字段契约】（WorkBuddy 产出，键名固定）
  date              "YYYY-MM-DD"，必须等于今天
  enabled           可选，显式 false 表示临时停用预计算
  good_news_ids     [消息id…]       ← 利好初筛结果
  deep_read         [{title,q1,q2,q4,q6,landing,landing_note,tier}…]      ← 消息精读
  chains            [{title,chain,sectors,landing,tier,event_id,event}…]  ← 受益链
  sector_picks      {"板块名": ["600001",…]}                              ← 每板块挑中的个股
  grades            {"600001": {grade,score,reason,…}}                    ← 六问定档
  industry_scores   [{sector,score,reason}…]                              ← 板块看好度打分
  sector_advice     {看好:[{sector,reason}], 回避:[sector…]}              ← 板块推荐
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from src.工具.logging_config import get_logger

logger = get_logger(__name__)

# src/分析/核心/预计算.py → src/配置/.ai_precomputed.json
_FILE = Path(__file__).resolve().parent.parent.parent / "配置" / ".ai_precomputed.json"

_cache: dict = {"mtime": 0.0, "data": None}


def _sanitize_chains(v: list) -> list:
    """🔴 v2.10.107（2026-10-21 左总"太乱了，只能调用同花顺板块"）：**板块名硬校验**。

    只允许「同花顺行业 90 + 概念 375」（共 465，见 `ths_sector.ths_sector_names()`）；
    不是的一律剔除，板块全非法的整条链路丢弃。

    起因：2026-10-21 早盘预计算按**旧申万三级清单**（336）写了 52 个板块名
    （IT服务Ⅲ/航海装备Ⅲ/机器人/铜…），这些名字在同花顺 90 里一个都没有；
    预计算命中后板块名被原样采用、绕过了 `benefit_chain._valid_sectors()`
    ⇒ 看板顶部板块条 15 个里 **9 个显示 `--`**。
    """
    try:
        from src.工具.ths_sector import is_ths_sector
    except Exception:
        return v
    out, bad, dropped, trimmed = [], set(), 0, 0
    for c in v:
        if not isinstance(c, dict):
            continue
        secs = [s for s in (c.get("sectors") or []) if isinstance(s, str)]
        good = [s for s in secs if is_ths_sector(s)]
        bad.update(s for s in secs if s not in good)
        if not good:
            dropped += 1
            continue
        if len(good) != len(secs):
            c = dict(c)
            c["sectors"] = good
            trimmed += 1
        out.append(c)
    if bad or dropped:
        _names = sorted(bad)
        logger.warning(
            f"AI预计算：chains 剔除 {len(_names)} 个非同花顺板块名 "
            f"({_names[:6]}{'…' if len(_names) > 6 else ''})；"
            f"整条丢弃 {dropped} 条、部分修剪 {trimmed} 条 ⇒ 板块口径=同花顺行业90+概念375"
        )
    return out


def load() -> dict | None:
    """读预计算结果；不可用（缺失/日期不符/禁用/异常）→ None。"""
    try:
        if not _FILE.exists():
            return None
        mt = _FILE.stat().st_mtime
        if _cache["data"] is not None and _cache["mtime"] == mt:
            return _cache["data"]

        d = json.loads(_FILE.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return None
        if d.get("enabled") is False:
            logger.info("AI预计算：已显式禁用（enabled=false）→ 走 DeepSeek")
            return None
        _fd = str(d.get("date", ""))
        if _fd != date.today().isoformat():
            logger.info(f"AI预计算：日期不符（文件 {_fd or '空'} / 今天 {date.today()}）→ 走 DeepSeek")
            return None

        if isinstance(d.get("chains"), list):
            d["chains"] = _sanitize_chains(d["chains"])   # v2.10.107：板块名只允许同花顺 90

        _cache["mtime"], _cache["data"] = mt, d
        return d
    except Exception as e:
        logger.warning(f"AI预计算读取失败（不影响选股，走 DeepSeek）: {e}")
        return None


def get(key: str):
    """取某个环节的预计算结果；不可用 → None（调用方据此回退调 LLM）。"""
    d = load()
    if not d:
        return None
    v = d.get(key)
    if v is None or v == [] or v == {}:
        return None
    return v


def hit(key: str) -> bool:
    """该环节是否有预计算结果（仅探测，不消费）。"""
    return get(key) is not None


def status() -> str:
    """给人看的一行状态（日志/自检用）。"""
    d = load()
    if not d:
        return "未启用（走 DeepSeek）"
    keys = [k for k in ("good_news_ids", "deep_read", "chains", "sector_picks",
                        "grades", "industry_scores")
            if d.get(k)]
    return f"已启用 date={d.get('date')} 环节={','.join(keys) or '空'}"
