# -*- coding: utf-8 -*-
"""深筛「多问法交叉验证」—— 影子模式（v2.9.39，2026-09-23）

【为什么】2026-09-23 实验（`回测/回测_深筛方法对比.py`，MiMo，741条/8天）结论：
  · 单换问法**没用**：rank +0.36% ／ bullbear +0.19% ／ score +0.13% ／ 现状AI分 **+0.51%**（最强）；
  · 但**多方法一致**的票显著更好：rank∩bullbear +0.50%/上涨54.7%、
    rank∩score∩bullbear **+0.76%/上涨60.0%**（单方法只有 +0.1~0.2% / 46%）。
  → 方向不是"换个更聪明的问法"，而是「**多视角交叉验证**：只推多方法都看好的票」。

【本模块做什么】**只记录、不改推送**（影子模式，零风险）：
  每天早盘扫描落盘后，对当天推荐票再跑 2 种问法（相对排序 rank + 买/不买对抗 bullbear），
  把结果写到 `日志/影子深筛/YYYY-MM-DD.json`，攒 2~3 周后统计"共识票 vs 非共识票"的实际表现，
  再决定要不要把"多方法一致"接进推力逻辑。

⚠️ 生产环境用 llm_client（DeepSeek）；回测时才用 MiMo。
⚠️ 全程 try 包住 —— 失败绝不影响推送。
"""
import json
import logging
from datetime import date
from pathlib import Path

from src.分析.核心.llm_client import llm_client

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[3]        # → 短线AI/
_SNAP = _ROOT / "src" / "配置" / ".morning_snapshot.json"
_OUT_DIR = _ROOT / "日志" / "影子深筛"

SYS_RANK = (
    "你是A股短线选股官。下面给出今天已推荐的候选股（编号 + 名称 + 板块 + AI分）。\n"
    "请按「**明天（次日）上涨的概率**」从高到低排序。\n"
    "排序重点：① 该股是否**真正直接受益**（不是沾边）② 催化是否强/新鲜 ③ 是否已高位透支。\n"
    '只输出 JSON（**不要理由、不要解释**）：{"order":[编号,编号,...]}（最优→最差，含全部编号）'
)

SYS_BULLBEAR = (
    "你是A股短线选股官。对下面每只候选股：\n"
    "1) 写出「**买它**的最强理由」（一句话）\n"
    "2) 写出「**不买它**的最强理由」（一句话）\n"
    "3) 综合给 0-100 分（越高=越值得短线买）\n"
    '只输出 JSON：{"items":[{"index":编号,"bull":"...","bear":"...","score":85}]}'
)


def _fmt(picks: list) -> str:
    return "\n".join(
        "%d. %s %s [%s档] 板块:%s AI分:%s" % (
            i, p.get("code", ""), p.get("name", ""), p.get("tier", "?"),
            p.get("sector") or "未标", p.get("ai_score") or 0)
        for i, p in enumerate(picks))


async def run_shadow_cross_verify() -> dict | None:
    """对当日推荐票跑 2 种问法并落盘。返回记录 dict（失败返回 None）。**不影响任何推送。**"""
    try:
        if not _SNAP.exists():
            return None
        d = json.loads(_SNAP.read_text(encoding="utf-8-sig"))
        picks = [p for p in (d.get("picks") or []) if p.get("code")]
        if len(picks) < 2:          # 少于 2 只，"排序/共识"没有意义
            return None
        if (d.get("date") or "") != date.today().isoformat():
            return None

        lines = _fmt(picks)
        rec = {"date": date.today().isoformat(), "n": len(picks), "picks": []}

        # ── v2.10.36（2026-10-12 左总："早上不要用任何 DeepSeek"）──
        # 两种问法改走 WorkBuddy 预计算（键 `shadow_cross`，按 code 对齐）；
        # 读不到 → 直接跳过本任务，**绝不回退 DeepSeek**（本任务只记录、不改推送，跳过零影响）。
        from src.分析.核心.预计算 import get as _pre
        _sc = _pre("shadow_cross")
        if not _sc:
            logger.info("影子深筛：无预计算结果 → 跳过（早盘禁调 DeepSeek，不影响推送）")
            return None

        _order_codes = [str(c) for c in (_sc.get("order") or [])]
        _items = {str(x.get("code")): x for x in (_sc.get("items") or []) if isinstance(x, dict)}

        # ── 问法1：相对排序（预计算结果，按 code 对齐）──
        rank_pos = {}
        for pos, c in enumerate(_order_codes):
            for i, p in enumerate(picks):
                if str(p.get("code")) == c and i not in rank_pos:
                    rank_pos[i] = pos + 1
                    break

        # ── 问法2：买/不买对抗 + 综合分（预计算结果）──
        bb = {}
        for i, p in enumerate(picks):
            it = _items.get(str(p.get("code")))
            if it:
                bb[i] = {"score": it.get("score"),
                         "bull": str(it.get("bull") or "")[:100],
                         "bear": str(it.get("bear") or "")[:100]}
        logger.info("影子深筛：用预计算结果（未调 LLM）排序 %d 只 / 对抗 %d 只", len(rank_pos), len(bb))

        for i, p in enumerate(picks):
            rec["picks"].append({
                "code": p.get("code"), "name": p.get("name"), "tier": p.get("tier"),
                "sector": p.get("sector"), "ai_score": p.get("ai_score"),
                "rank_pos": rank_pos.get(i), "rank_total": len(rank_pos) or None,
                "bb_score": (bb.get(i) or {}).get("score"),
                "bull": (bb.get(i) or {}).get("bull"),
                "bear": (bb.get(i) or {}).get("bear"),
            })

        _OUT_DIR.mkdir(parents=True, exist_ok=True)
        f = _OUT_DIR / (rec["date"] + ".json")
        f.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("影子深筛已记录 %d 只（排序问法 %d 只 / 对抗问法 %d 只）→ %s",
                    len(picks), len(rank_pos), len(bb), f.name)
        return rec
    except Exception as e:
        logger.warning("影子深筛失败(不影响推送): %s", e)
        return None
