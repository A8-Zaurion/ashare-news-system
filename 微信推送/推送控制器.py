"""
微信推送控制器 —— 所有微信推送的格式化+发送集中在这里。
桌面独立模块，通过 sys.path 引用短线项目源文件。

项目中各调度文件调用这里的函数，不直接调 pushplus.send()。
改推送内容、格式、条件 → 只改这个文件。

调度时机由 orchestrator 的 cron 控制，推送控制器只负责格式化+发送，
不做时段拦截（不再吞推送）。
"""

import sys
sys.path.insert(0, r"C:\Users\44924\Desktop\hello\短线AI")

from src.展示.pushers.pushplus import send as _send
from datetime import datetime, timezone, timedelta, time as _time

BEIJING_TZ = timezone(timedelta(hours=8))


# ═══════════════════════════════════════════════════════════
# 早盘 SAB 扫描推送（仅保留早盘，午盘/盘中已删除）
# ═══════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════
# v2.10.74（2026-10-18 左总："早盘选股删了，不要推微信"）
#   选股**照跑**（看板今日追踪 / 模拟盘 9:31 买入都读它落的 .morning_snapshot.json），
#   只是**不发微信**。
#   ⚠️ 必须 return True（= 对外报"已处理"）：
#      返回 False 会让 orchestrator 认作推送失败 → 60 秒后反复补推、重跑选股烧 token，
#      且 .catchup 永远不写 morning → 每轮都判"没推过"。
#   回滚：PUSH_MORNING_SCAN 改回 True。
# ══════════════════════════════════════════════════════════════════════
PUSH_MORNING_SCAN = False


async def push_sab_scan(emoji: str, window: str, lines: list) -> bool:
    """早盘(9:15) 选股推送 —— v2.10.74 起微信推送已关闭，只保留选股本身。"""
    if not PUSH_MORNING_SCAN:
        return True
    return await _send(f"{window}扫描", "\n".join(lines))


async def push_sab_correction(emoji: str, window: str, lines: list) -> bool:
    """早盘(9:30) 确认纠正"""
    return await _send(f"{emoji} {window}确认", "\n".join(lines))


# ═══════════════════════════════════════════════════════════
# 盘中实时推送 — 已禁用（仅保留早盘）
# ═══════════════════════════════════════════════════════════
async def push_policy_alert(title: str, content: str, source: str, tier_label: str) -> bool:
    """政策消息秒推 — 已禁用"""
    return False


async def push_urgent_alert(title: str, content: str, source: str, tier_label: str, tier: str) -> bool:
    """紧急推送 — 已禁用"""
    return False


async def push_evidence_report(title: str, stock_tag: str, body: str) -> bool:
    """S/A级证据链报告 — 已禁用"""
    return False


# ═══════════════════════════════════════════════════════════
# 时段小结推送（只保留早盘/全天/晚间）
# ═══════════════════════════════════════════════════════════
async def push_morning_review(lines: list) -> bool:
    """早盘小结 (11:30) — 已禁用（v2.6.3 推送精简：列表=实际，仅保留早盘4项）"""
    return False


async def push_midday_review(lines: list) -> bool:
    """午盘小结 — 已禁用"""
    return False


async def push_closing_review(parts: list) -> bool:
    """全天复盘 (15:05) — 盘后也推"""
    return await _send("全天复盘", "\n\n".join(parts))


# ═══════════════════════════════════════════════════════════
# 其他定时推送
# ═══════════════════════════════════════════════════════════
async def push_intraday_picks(lines: list) -> bool:
    """盘中选股机会 — 已禁用"""
    return False


async def push_evening_review(review_text: str) -> bool:
    """晚间复盘 — 已禁用"""
    return False


async def push_morning_brief(brief_text: str) -> bool:
    """盘前简报 (8:30) — 已禁用（v2.6.3 推送精简：列表=实际，仅保留早盘3项，v2.7.13 删9:20竞价）"""
    return False

