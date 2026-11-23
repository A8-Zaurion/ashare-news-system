# -*- coding: utf-8 -*-
"""导出「AI 预计算」待判断输入（v2.10.28）—— **纯读，不调 AI、零 token**。

左总 2026-10-10："早盘推票整一个流程交给你。"
本脚本把服务**喂给 AI 的那份输入**原样导出，供 WorkBuddy 判断后写回
`配置/.ai_precomputed.json`（服务侧 9 个取数点会优先读它）。

用法：
    python 工具/导出_AI预计算输入.py 2026-10-09          # 环节1：窗口消息（供初筛）
    python 工具/导出_AI预计算输入.py 2026-10-09 2        # 环节2：初筛结果全文（供精读）

输出目录： src/配置/_pre_input/
"""
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.分析.核心.ai_news_filter import LIMIT_BLOCK_KW   # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-10-09"
STAGE = int(sys.argv[2]) if len(sys.argv) > 2 else 1

DB = ROOT / "src" / "存储" / "ashare_news.db"
OUT = ROOT / "src" / "配置" / "_pre_input"
SRC = ("cls", "sina", "eastmoney", "ths", "wallstreetcn")
MAXN = 700          # 与 ai_news_filter._SINGLE_PASS_MAX 一致
TITLE_CHARS = 60    # 与 _TITLE_CHARS 一致
SNIPPET_CHARS = 60  # 与 _SNIPPET_CHARS 一致
_TIER_RANK = {"S": 0, "A": 1, "B": 2, "C": 3}


def _prev_day(d: date) -> date:
    p = d - timedelta(days=1)
    while p.weekday() >= 5:
        p -= timedelta(days=1)
    return p


def _fp(title: str, content: str) -> str:
    t = re.sub(r"[\s\W_]+", "", title or "")[:30]
    if len(t) >= 6:
        return t
    return re.sub(r"[\s\W_]+", "", content or "")[:40]


def load_window(day: str):
    """隔夜窗口 [前一交易日 15:00, 当日 09:00)，与选股口径一致。"""
    d = datetime.strptime(day, "%Y-%m-%d").date()
    lo = f"{_prev_day(d):%Y-%m-%d} 15:00"
    hi = f"{d:%Y-%m-%d} 09:00"
    con = sqlite3.connect(str(DB))
    rows = con.execute(
        "SELECT id,source_id,title,content,published_at,tags,tier,importance "
        "FROM news_items WHERE published_at>=? AND published_at<? ORDER BY published_at",
        (lo, hi),
    ).fetchall()
    con.close()
    return lo, hi, rows


def _sync_legal_sectors():
    """每次导出前重建 `00_合法板块名.txt`。

    🔴 v2.10.116（2026-10-21）：这个文件原来靠手工维护，10-10 生成后一直没跟着变，
    导致 10-21 我照它写了 52 个**申万三级**名 ⇒ 看板板块条 9 个显示 `--`；
    后来白名单放开成 465 个（行业 90 + 概念 375）时它又没跟上，只有 90 个行业。
    ⇒ 改成**每次导出自动重建**，与代码白名单 `ths_sector.industry_names()+concept_names()` 同源，
      再也不会两边不一致。
    """
    try:
        from src.工具.ths_sector import industry_names, concept_names
        inds, cons = industry_names(), concept_names()
        names = list(inds) + [c for c in cons if c not in set(inds)]
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "00_合法板块名.txt").write_text("、".join(names), encoding="utf-8")
        print(f"合法板块名 {len(names)} 个（行业 {len(inds)} + 概念 {len(cons)}）已同步")
    except Exception as e:
        print(f"⚠ 合法板块名重建失败（沿用现有文件）：{type(e).__name__}: {e}")


def main():
    _sync_legal_sectors()
    lo, hi, rows = load_window(DAY)
    print(f"隔夜窗口 {lo} → {hi}｜原始 {len(rows)} 条")

    if STAGE == 1:
        # ── 环节1：与 ai_news_filter 前置口径一致（源过滤 + 涨跌停排除 + 去重 + 档位排序 + 截断）──
        items = []
        for _id, sid, title, content, pub, tags, tier, imp in rows:
            if (sid or "") not in SRC:
                continue
            if any(kw in (title or "") for kw in LIMIT_BLOCK_KW):
                continue
            items.append({"id": _id, "title": title or "", "content": content or "",
                          "tier": (tier or "").upper(), "imp": imp or 0})
        seen, uniq = set(), []
        for it in items:
            fp = _fp(it["title"], it["content"])
            if fp in seen:
                continue
            seen.add(fp)
            uniq.append(it)
        uniq.sort(key=lambda x: (_TIER_RANK.get(x["tier"], 4), -x["imp"]))
        kept_full = len(uniq)
        uniq = uniq[:MAXN]

        out = [{"i": i, "id": it["id"], "tier": it["tier"], "imp": it["imp"],
                "title": it["title"][:TITLE_CHARS], "snippet": it["content"][:SNIPPET_CHARS]}
               for i, it in enumerate(uniq)]
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"01_消息_{DAY}.json"
        p.write_text(json.dumps({"date": DAY, "window": [lo, hi], "stage": "消息初筛",
                                 "note": "tier/imp 是系统给的参考；请从**全局**挑出对A股短线有真实影响的好消息",
                                 "items": out}, ensure_ascii=False, indent=1), encoding="utf-8")
        # 同时出一份**纯文本**（一行一条）—— JSON 缩进后行数太多，不便直接阅读判断
        t = OUT / f"01_消息_{DAY}.txt"
        t.write_text("\n".join(
            f"[{it['i']}] [{it['tier']}·{it['imp']}] {it['title']} ｜ {it['snippet']}"
            for it in out
        ), encoding="utf-8")
        print(f"前置过滤后 {kept_full} 条 → 取前 {len(out)} 条")
        print(f"输出：{p.name} + {t.name}（txt {t.stat().st_size//1024} KB）")

    elif STAGE == 2:
        # ── 环节2：把「我选中的好消息」全文导出，供精读 ──
        pre = json.loads((ROOT / "src" / "配置" / ".ai_precomputed.json").read_text(encoding="utf-8"))
        ids = {str(x) for x in (pre.get("good_news_ids") or [])}
        picked = [r for r in rows if str(r[0]) in ids]
        out = [{"i": i, "id": r[0], "tier": (r[6] or "").upper(),
                "tags": r[5] or "",
                "title": r[2] or "", "content": (r[3] or "")[:400]}
               for i, r in enumerate(picked)]
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"02_精读输入_{DAY}.json"
        p.write_text(json.dumps({"date": DAY, "stage": "消息精读",
                                 "note": "tier/tags 决定档位：政策(cat:政策 或 tier=S)→S（部委级→A）；tier=A→A；其余→B",
                                 "items": out}, ensure_ascii=False, indent=1), encoding="utf-8")
        t = OUT / f"02_精读输入_{DAY}.txt"
        t.write_text("\n\n".join(
            f"[{it['i']}] id={it['id']} tier={it['tier']} tags={it['tags']}\n{it['title']}\n{it['content']}"
            for it in out), encoding="utf-8")
        print(f"初筛选中 {len(out)} 条 → 输出：{p.name} + {t.name}（txt {t.stat().st_size//1024} KB）")

    elif STAGE == 3:
        # ── 环节3：跑「板块→成分股」候选生成 + 取实时行情，导出六问定档输入 ──
        # 复用服务原函数（粗筛直通 → 零 AI 调用），保证候选与生产完全一致。
        import asyncio

        class _It:
            __slots__ = ("id", "title", "content", "tags", "tier", "published_at")

            def __init__(self, r):
                self.id, self.title, self.content = r[0], r[2] or "", r[3] or ""
                self.tags = json.loads(r[5]) if r[5] and str(r[5]).startswith("[") else []
                self.tier, self.published_at = (r[6] or "").upper(), r[4]

        async def _run():
            from src.分析.核心.ai_penetration import _merge_sector_candidates, _fetch_price_context
            from src.分析.核心.预计算 import get as _pre
            _chains = _pre("chains") or []
            news = [_It(r) for r in rows]
            picks = await _merge_sector_candidates([], _chains, news)
            codes = [p["code"] for p in picks]
            pc = await _fetch_price_context(codes)
            items = []
            for i, p in enumerate(picks):
                c = p["code"]
                x = pc.get(c, {})
                items.append({
                    "i": i, "code": c, "name": x.get("name") or "",
                    "price": round(x.get("price", 0), 2), "pct": round(x.get("pct", 0), 2),
                    "pct_3d": round(x.get("pct_3d", 0), 2),
                    "turnover": round(x.get("turnover", 0), 2), "cap": round(x.get("cap", 0), 1),
                    "tier": p.get("msg_tier", "B"), "landing": p.get("landing", ""),
                    "sector": p.get("conduction_sector", ""),
                    "ctx": (p.get("titles") or [""])[0],
                })
            return items

        items = asyncio.run(_run())
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"07_定档输入_{DAY}.json"
        p.write_text(json.dumps({"date": DAY, "stage": "六问定档",
                                 "note": "对每只打 0-100 利好强度分；<40 淘汰；给 biz_ok/has_catalyst/no_risk 三个 0/1 标记 + logic 推断链",
                                 "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        t = OUT / f"07_定档输入_{DAY}.txt"
        t.write_text("\n".join(
            f"[{it['i']}] {it['code']} {it['name']} | 现价{it['price']} | 今日{it['pct']:+.2f}% | "
            f"3日{it['pct_3d']:+.2f}% | 换手{it['turnover']:.1f}% | 流通{it['cap']:.0f}亿 | "
            f"档{it['tier']} | 落地{it['landing'] or '-'} | 板块{it['sector']} ｜ {it['ctx'][:70]}"
            for it in items), encoding="utf-8")
        print(f"候选 {len(items)} 只 → 输出：{p.name} + {t.name}")


if __name__ == "__main__":
    main()
