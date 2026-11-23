# -*- coding: utf-8 -*-
"""端到端验证：让服务**真的**用预计算结果跑出「板块 → 成分股」候选（v2.10.28）。

左总 2026-10-10："拿昨天的数据回测试试"。

本脚本**不调任何 LLM**（挑股当前是「粗筛直通」，本就零 AI 调用）：
  读 .ai_precomputed.json 的 chains → 调 _merge_sector_candidates →
  输出「选中板块 / 每板块候选数 / 市值区间 / 合计票量」。

用法：python 工具/验证_预计算链路.py 2026-10-09
"""
import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-10-09"
DB = ROOT / "src" / "存储" / "ashare_news.db"


class _It:
    """最小 NewsItem 替身（_build_stock_day_signals 只读 title/tags）。"""
    __slots__ = ("id", "title", "content", "tags", "tier", "published_at")

    def __init__(self, r):
        self.id, self.title, self.content = r[0], r[1] or "", r[2] or ""
        self.tags = json.loads(r[3]) if r[3] and r[3].startswith("[") else []
        self.tier, self.published_at = r[4], r[5]


def _prev_day(d):
    p = d - timedelta(days=1)
    while p.weekday() >= 5:
        p -= timedelta(days=1)
    return p


def load_news(day):
    d = datetime.strptime(day, "%Y-%m-%d").date()
    lo, hi = f"{_prev_day(d):%Y-%m-%d} 15:00", f"{d:%Y-%m-%d} 09:00"
    con = sqlite3.connect(str(DB))
    rows = con.execute(
        "SELECT id,title,content,tags,tier,published_at FROM news_items "
        "WHERE published_at>=? AND published_at<?", (lo, hi)).fetchall()
    con.close()
    return [_It(r) for r in rows]


async def main():
    from src.分析.核心.ai_penetration import _merge_sector_candidates
    from src.分析.核心.预计算 import status, get

    print(f"=== 预计算链路端到端验证 · 数据日 {DAY} ===")
    print("预计算状态:", status())
    chains = get("chains")
    if not chains:
        print("❌ 无 chains 预计算，退出")
        return
    print(f"chains = {len(chains)} 条")

    news = load_news(DAY)
    print(f"窗口消息 = {len(news)} 条（供构建当天个股利好/利空表）\n")

    picks = await _merge_sector_candidates([], chains, news)

    # 汇总：按板块分组
    from collections import OrderedDict
    by_sec = OrderedDict()
    for p in picks:
        by_sec.setdefault(p.get("conduction_sector", "?"), []).append(p["code"])

    print("=" * 78)
    print(f"✅ 候选股合计 {len(picks)} 只，分布在 {len(by_sec)} 个板块：")
    print(f"{'板块':<16}{'候选数':>6}  {'档位':>4}  样例代码")
    tier_of = {p["code"]: p.get("msg_tier", "B") for p in picks}
    for sec, codes in by_sec.items():
        sample = ",".join(codes[:5])
        print(f"{sec:<16}{len(codes):>6}  {tier_of[codes[0]]:>4}  {sample}")
    print("=" * 78)

    # 落盘：候选清单 + 供六问定档用的输入（服务侧再补行情后即可判档）
    out = ROOT / "src" / "配置" / "_pre_input"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"06_候选清单_{DAY}.json").write_text(
        json.dumps({"date": DAY, "total": len(picks),
                    "by_sector": {s: c for s, c in by_sec.items()},
                    "picks": [{"code": p["code"], "sector": p.get("conduction_sector"),
                               "tier": p.get("msg_tier"), "landing": p.get("landing")}
                              for p in picks]},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n候选清单已落盘：{out / f'06_候选清单_{DAY}.json'}")


if __name__ == "__main__":
    asyncio.run(main())
