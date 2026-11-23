# -*- coding: utf-8 -*-
"""把 `.ai_precomputed.json` 的 chains 板块名统一成「同花顺行业 90」。

## 为什么
`预计算.py` 已有硬校验：板块名不在同花顺 90 里 → 剔除、板块全非法→整条丢弃
（v2.10.107）。若不先清洗文件，校验会把**整批 chains 丢掉** ⇒ 受益链环节拿不到预计算
⇒ 可能回退 AI（烧 token）或直接不出票。

## 规则（与 `修链_板块转同花顺.py` 同一套，零猜测）
1. 名字已是同花顺 → 保留
2. 否则用 `sector_constituents.json` 里该板块的成分股反查同花顺行业
   （命中 ≥2 且占比 ≥50% 才算）；同一条链路内映射后重名 → 去重
3. 反查不出 → 丢弃该板块；整条 sectors 空了 → 丢弃这条链路

## 用法
    python 工具/修预计算_板块转同花顺.py --dry-run
    python 工具/修预计算_板块转同花顺.py
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.工具.ths_sector import normalize_by_codes, is_ths_sector  # noqa: E402

FILE = ROOT / "src" / "配置" / ".ai_precomputed.json"
CONST_FILE = ROOT / "src" / "配置" / "sector_constituents.json"
LINKS_FILE = ROOT / "src" / "配置" / ".board_links.json"


def _link_codes(name: str) -> list[str]:
    """兜底：当天链路落盘里该板块实际带的票（比通用成分股表更贴近真实）。

    ⚠️ 优先读**转换前的备份**（`.bak-申万转同花顺`）—— 现文件已被转成同花顺名，
    用现文件查旧申万名必然查不到。
    """
    for p in (LINKS_FILE.with_name(LINKS_FILE.name + ".bak-申万转同花顺"), LINKS_FILE):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            v = (d.get("stocks") or {}).get(name)
            if v:
                return [str(x.get("code")) for x in v if x.get("code")]
        except Exception:
            continue
    return []


def _const_codes(name: str) -> list[str]:
    try:
        d = json.loads(CONST_FILE.read_text(encoding="utf-8"))
        v = d.get(name)
        return [str(x) for x in v] if isinstance(v, list) else []
    except Exception:
        return []


def main() -> int:
    dry = "--dry-run" in sys.argv
    d = json.loads(FILE.read_text(encoding="utf-8"))
    chains = d.get("chains") or []
    print(f"原 chains: {len(chains)}")

    mapped: dict[str, str] = {}     # 旧名 → 同花顺名（本次会话内复用）
    dropped_names: set[str] = set()
    out, dropped_chain = [], 0
    touched = 0

    def conv(name: str) -> str | None:
        if is_ths_sector(name):
            return name
        if name in mapped:
            return mapped[name]
        codes = _link_codes(name) or _const_codes(name)
        if not codes:
            dropped_names.add(name)
            return None
        tgt, _hit, _r = normalize_by_codes(codes)
        if tgt:
            mapped[name] = tgt
        else:
            dropped_names.add(name)
        return tgt

    for c in chains:
        if not isinstance(c, dict):
            continue
        secs = [s for s in (c.get("sectors") or []) if isinstance(s, str)]
        new_secs, seen = [], set()
        for s in secs:
            t = conv(s)
            if t and t not in seen:
                seen.add(t)
                new_secs.append(t)
        if not new_secs:
            dropped_chain += 1
            continue
        if new_secs != secs:
            c = dict(c)
            c["sectors"] = new_secs
            touched += 1
        out.append(c)

    print(f"清洗后 chains: {len(out)}（改写 {touched} 条 / 整条丢弃 {dropped_chain} 条）")
    print(f"映射表 {len(mapped)} 条: " + "、".join(f"{k}→{v}" for k, v in list(mapped.items())[:12]) + ("…" if len(mapped) > 12 else ""))
    print(f"丢弃的板块名 {len(dropped_names)}: {'、'.join(sorted(dropped_names))}")

    bad = sorted({s for c in out for s in (c.get("sectors") or []) if not is_ths_sector(s)})
    print(f"非同花顺残留: {bad or '无 ✅'}")

    if dry:
        print("\n（--dry-run：未写文件）")
        return 0
    if bad:
        print("\n✗ 仍有非同花顺名，拒绝写入")
        return 2

    bak = FILE.with_name(FILE.name + ".bak-申万转同花顺")
    shutil.copy2(FILE, bak)
    d["chains"] = out
    d["ths_fixed_at"] = "2026-10-21"
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n✅ 已写入（备份 {bak.name}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
