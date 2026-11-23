# -*- coding: utf-8 -*-
"""装配「AI 预计算」契约（WorkBuddy 早盘预计算辅助脚本，v1）。

**只做文件合并，不调 AI、不碰源码**。
把 `_pre_input/` 下各环节子代理产出的 JSON 合并进
`src/配置/.ai_precomputed.json`（服务侧 9 个取数点优先读它）。

用法：
    python 工具/_装配预计算.py 2026-10-13 ids      # 初筛 → good_news_ids
    python 工具/_装配预计算.py 2026-10-13 deep     # 精读 → deep_read + 生成 04 受益链输入
    python 工具/_装配预计算.py 2026-10-13 chains   # 受益链 → chains
    python 工具/_装配预计算.py 2026-10-13 grades   # 定档 → grades（存活者）
    python 工具/_装配预计算.py 2026-10-13 show     # 打印契约现状
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-10-13"
ACT = sys.argv[2] if len(sys.argv) > 2 else "show"
OUT = ROOT / "src" / "配置" / "_pre_input"
# 2026-10-14：外部「守护」会在 1 秒内移走**不完整**的生产契约 ⇒ 中间环节写到 staging。
# 设 PRE_TARGET=staging 即改写到 _pre_input/TMP_预计算staging.json；不设 = 原行为（生产路径）。
if os.environ.get("PRE_TARGET", "").strip() == "staging":
    PRE = OUT / "TMP_预计算staging.json"
else:
    PRE = ROOT / "src" / "配置" / ".ai_precomputed.json"


def _j(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _load_pre() -> dict:
    if PRE.exists():
        try:
            return _j(PRE)
        except Exception:
            return {}
    return {}


def _save_pre(d: dict):
    PRE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _news_map():
    """01 消息 json：编号 → {id,tier,imp,title,snippet}"""
    d = _j(OUT / f"01_消息_{DAY}.json")
    return {it["i"]: it for it in d["items"]}


def _read_map():
    """02 精读输入 json：编号 → {id,tier,tags,title,content}"""
    d = _j(OUT / f"02_精读输入_{DAY}.json")
    return {it["i"]: it for it in d["items"]}


def act_ids():
    nm = _news_map()
    picks = _j(OUT / "01_初筛结果.json")["picks"]
    ids, bad = [], []
    for p in picks:
        i = int(p["index"])
        it = nm.get(i)
        if not it:
            bad.append(i)
            continue
        ids.append(it["id"])
    d = _load_pre()
    d.update({"date": DAY, "by": "workbuddy-早盘预计算", "good_news_ids": ids})
    _save_pre(d)
    print(f"good_news_ids = {len(ids)} 条（越界忽略 {len(bad)}）")


def _tags_of(base) -> list:
    t = base.get("tags") or ""
    if isinstance(t, list):
        return t
    try:
        return json.loads(t) if str(t).startswith("[") else []
    except Exception:
        return []


def _tier_of(idx: int, base: dict, res_by_idx: dict) -> str:
    """档位按机械规则算（与 news_deep_read.py 一致）：
    政策(cat:政策 或 tier=S) → ministry 则 A，否则 S；tier=A → A；其余 → B。"""
    _nt = (base.get("tier") or "").strip().upper()
    _is_policy = ("cat:政策" in _tags_of(base)) or _nt == "S"
    if _is_policy:
        return "A" if str(res_by_idx.get(idx, {}).get("policy_level", "")).strip() == "ministry" else "S"
    return "A" if _nt == "A" else "B"


def act_deep():
    rm = _read_map()
    res = _j(OUT / "03_精读结果.json")["items"]
    res_by_idx = {int(r.get("index")): r for r in res if str(r.get("index", "")).strip() != ""}
    deep, lines, bad = [], [], 0
    for it in res:
        i = int(it.get("index"))
        base = rm.get(i)
        if not base:
            bad += 1
            continue
        deep.append({
            "code": base["id"], "title": base["title"], "q1": it.get("q1", ""),
            "q2": it.get("q2", ""), "q4": it.get("q4", ""), "q6": it.get("q6", ""),
            "landing": it.get("landing", ""), "landing_note": it.get("landing_note", ""),
            "tier": _tier_of(i, base, res_by_idx),
        })
        lines.append(
            f"{i}. {base['title']}\n"
            f"   改了啥:{it.get('q1','')}\n"
            f"   幅度:{it.get('q2','')}\n"
            f"   周期:{it.get('q4','')}\n"
            f"   落地性:{it.get('landing','')} {it.get('landing_note','')}"
        )
    (OUT / f"04_受益链输入_{DAY}.txt").write_text("\n\n".join(lines), encoding="utf-8")
    d = _load_pre()
    d["date"] = DAY
    d["by"] = "workbuddy-早盘预计算"
    d["deep_read"] = deep
    _save_pre(d)
    print(f"deep_read = {len(deep)} 条（越界 {bad}）；04_受益链输入 已生成")


def act_chains():
    rm = _read_map()
    res_by_idx = {int(r.get("index")): r for r in _j(OUT / "03_精读结果.json")["items"]
                  if str(r.get("index", "")).strip() != ""}
    res = _j(OUT / "05_受益链结果.json")["items"]
    chains, bad = [], 0
    for it in res:
        i = int(it.get("index"))
        base = rm.get(i)
        if not base:
            bad += 1
            continue
        chains.append({
            "title": it.get("title") or base["title"],
            "chain": it.get("chain", ""),
            "sectors": it.get("sectors", []) or [],
            "landing": it.get("landing", ""),
            "tier": _tier_of(i, base, res_by_idx),
            "event_id": it.get("event_id"),
            "event": it.get("event", ""),
        })
    d = _load_pre()
    d["date"] = DAY
    d["by"] = "workbuddy-早盘预计算"
    d["chains"] = chains
    _save_pre(d)
    withsec = sum(1 for c in chains if c["sectors"])
    print(f"chains = {len(chains)} 条（有板块 {withsec}，越界 {bad}）")


def act_grades():
    grades, total, skipped = {}, 0, 0
    files = sorted(p for p in OUT.glob("08*.json"))
    for f in files:
        d = _j(f)
        if str(d.get("date", "")) != DAY:      # 防串到上一轮的 08*.json
            continue
        for s in (d.get("skip") or []):
            skipped += 1
        for p in (d.get("picks") or []):
            code = str(p.get("code", ""))
            if not code:
                continue
            try:
                sc = int(p.get("ai_score") or p.get("score") or 0)
            except (TypeError, ValueError):
                sc = 0
            if sc < 40:
                continue
            grades[code] = {
                "ai_score": sc,
                "ai_reason": str(p.get("ai_reason") or p.get("reason") or ""),
                "ai_logic": str(p.get("ai_logic") or p.get("logic") or ""),
                "biz_ok": p.get("biz_ok"), "has_catalyst": p.get("has_catalyst"),
                "no_risk": p.get("no_risk"),
                "grade": str(p.get("grade") or p.get("tier") or "B"),
                "ai_passed": True,
            }
            total += 1
    d = _load_pre()
    d["date"] = DAY
    d["by"] = "workbuddy-早盘预计算"
    d["grades"] = grades
    _save_pre(d)
    from collections import Counter
    print(f"grades = {len(grades)} 只（原始 {total}，skip {skipped}）档位 {dict(Counter(v['grade'] for v in grades.values()))}")


def act_show():
    d = _load_pre()
    if not d:
        print("无契约文件")
        return
    for k, v in d.items():
        n = len(v) if isinstance(v, (list, dict)) else v
        print(f"  {k}: {n}")
    print("status:", __import__("src.分析.核心.预计算", fromlist=["status"]).status())


{"ids": act_ids, "deep": act_deep, "chains": act_chains,
 "grades": act_grades, "show": act_show}.get(ACT, act_show)()
