# -*- coding: utf-8 -*-
"""全链路验证：服务**整条选股链路**用预计算结果跑通，**零 LLM 调用**（v2.10.28）。

左总 2026-10-10："拿昨天的数据回测试试"。

做法：
  · 走真实入口 ai_penetration(picks=[], news_items)
  · **把 llm_client.chat_json / chat_text 换成"一调就报错"** ——
    任何一环没命中预计算、想偷偷调 DeepSeek，都会立刻抛错暴露（守护左总的 API）。
  · 注：v2.10.26 的利空层已于 2026-10-10 整体删除，链路里只剩利好侧。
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
    __slots__ = ("id", "title", "content", "tags", "tier", "importance", "published_at", "source_id", "url")

    def __init__(self, r):
        self.id, self.source_id, self.title, self.content = r[0], r[1], r[2] or "", r[3] or ""
        self.published_at = r[4]
        self.tags = json.loads(r[5]) if r[5] and str(r[5]).startswith("[") else []
        self.tier, self.importance, self.url = (r[6] or "").upper(), r[7] or 0, ""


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
        "SELECT id,source_id,title,content,published_at,tags,tier,importance FROM news_items "
        "WHERE published_at>=? AND published_at<? ORDER BY published_at", (lo, hi)).fetchall()
    con.close()
    return [_It(r) for r in rows]


async def main():
    import src.分析.核心.ai_penetration as ap
    from src.分析.核心.预计算 import status

    # ① v2.10.26 的利空层已整体删除（左总 2026-10-10）→ 无利空桩需要打

    # ② LLM 守门：任何一环想调模型 → 当场抛错
    calls = []

    class _Boom:
        async def chat_json(self, **kw):
            calls.append("chat_json")
            raise RuntimeError("🚨 预计算未命中，试图调用 LLM！")
        async def chat_text(self, **kw):
            calls.append("chat_text")
            raise RuntimeError("🚨 预计算未命中，试图调用 LLM！")
    import src.分析.核心.llm_client as lc
    lc.llm_client = _Boom()
    import src.分析.核心.ai_news_filter as anf
    anf.llm_client = _Boom()

    # ③ 🔴 v2.10.114（2026-10-21 左总"先把 bug 修了"）：**看板落盘守门**
    #   本脚本走的是**真实出票入口** `ai_penetration()`，它内部会调 `_dump_board_links()`
    #   写 `.board_links.json`。2026-10-21 早盘事故就是这么来的：
    #   我跑验证 → 写出 163 只票的链路（date=今天）→ 看板"有票"，但
    #   `manual_deep` 没跑、`.morning_snapshot.json` 还停在昨天 ⇒ **模拟盘一只都买不了**。
    #   验证只该回答"链路能不能跑通"，**不该动任何生产数据** ⇒ 这里替换成空函数。
    _blocked: list[str] = []

    def _noop_dump(*a, **kw):
        _blocked.append("_dump_board_links")
    ap._dump_board_links = _noop_dump

    print(f"=== 全链路验证 · 数据日 {DAY} ===")
    print("预计算状态:", status())
    news = load_news(DAY)
    print(f"窗口消息 {len(news)} 条\n")

    picks, ok = await ap.ai_penetration([], news)
    print()
    print("=" * 74)
    print(f"最终产出 {len(picks)} 只（ai_ok={ok}）｜LLM 调用次数 = {len(calls)}")
    from collections import Counter
    print("档位分布:", dict(Counter(p.get("grade", "?") for p in picks)))
    print("板块分布:", dict(Counter(p.get("conduction_sector", "?") for p in picks)))
    print("=" * 74)
    print(f"\n{'代码':<8}{'档':<3}{'分':<5}{'板块':<12}理由")
    for p in sorted(picks, key=lambda x: ({"S": 0, "A": 1, "B": 2}.get(x.get("grade"), 9),
                                          -(x.get("ai_score", 0))))[:25]:
        print(f"{p['code']:<8}{p.get('grade',''):<3}{p.get('ai_score',0):<5}"
              f"{p.get('conduction_sector',''):<12}{str(p.get('ai_reason',''))[:34]}")
    if calls:
        print("\n🚨🚨🚨 有环节未命中预计算、试图调 LLM：", calls)
    else:
        print("\n✅ 全程零 LLM 调用 —— 整条链路都吃到了预计算结果")
    print(f"🛡 看板落盘已拦截 {len(_blocked)} 次（验证不改生产数据）"
          if _blocked else "🛡 本轮没有触发看板落盘")


if __name__ == "__main__":
    asyncio.run(main())
