# -*- coding: utf-8 -*-
"""诊断候选池瓶颈：真实候选数 vs limit 截断；discover 贡献量。"""
import asyncio
import sys
from collections import Counter

sys.path.insert(0, r"C:\Users\44924\Desktop\hello\短线AI")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src.分析.核心.stock_picker import get_picks
from src.工具.trading_window import calc_lookback_hours


async def main():
    hours = calc_lookback_hours()
    print(f"窗口: {hours}h")

    # 大 limit 看真实候选数
    picks = await get_picks(hours=hours, limit=500)
    print(f"真实候选总数（limit=500）: {len(picks)}")
    grades = Counter(p["grade"] for p in picks)
    print("档位分布:", dict(grades))

    # 50 截断 vs 真实
    picks50 = await get_picks(hours=hours, limit=50)
    print(f"limit=50 截断后: {len(picks50)} 只")

    # 各档分数分布
    print("\n按分数段:")
    buckets = [(0, 12), (13, 31), (32, 34), (35, 49), (50, 64), (65, 99)]
    for lo, hi in buckets:
        n = sum(1 for p in picks if lo <= p["score"] <= hi)
        print(f"  [{lo:>2},{hi:>3}]: {n}只")


asyncio.run(main())
