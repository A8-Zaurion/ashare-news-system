# -*- coding: utf-8 -*-
"""把 `.board_links.json` 的板块名统一成「同花顺行业 90」（一次性修数据）。

## 规则（2026-10-21 左总"太乱了，只能调用同花顺板块"）
1. 板块**有成分股** → 用成分股反查同花顺行业（`ths_sector.normalize_by_codes`，零猜测）
   多个板块映射到同一同花顺行业 → **合并**（stocks 去重、msg_count/stock_count 重算）
2. 板块**没有成分股** → 名字正好是同花顺行业才留，否则**丢弃该板块及其 links**
3. 四处字段一起改（昨晚踩过只改一半的坑）：
   `sectors[].name / sw1 / sw1_display`、`links[].sector`、`stocks` 的键

## 用法
    python 工具/修链_板块转同花顺.py            # 直接改（自动备份）
    python 工具/修链_板块转同花顺.py --dry-run  # 只看映射结果
"""
from __future__ import annotations

import json
import sys
import shutil
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.工具.ths_sector import (  # noqa: E402
    normalize_by_codes, is_ths_sector, ths_sector_names,
)

FILE = ROOT / "src" / "配置" / ".board_links.json"
CONST_FILE = ROOT / "src" / "配置" / "sector_constituents.json"


def _const_codes(name: str) -> list[str]:
    """申万三级板块的成分股（兜底数据源，只用于「落盘里没带票」的板块）。"""
    try:
        d = json.loads(CONST_FILE.read_text(encoding="utf-8"))
        v = d.get(name)
        return [str(x) for x in v] if isinstance(v, list) else []
    except Exception:
        return []


def main() -> int:
    dry = "--dry-run" in sys.argv
    if not FILE.exists():
        print(f"✗ 文件不存在: {FILE}")
        return 1
    d = json.loads(FILE.read_text(encoding="utf-8"))
    stocks: dict = d.get("stocks") or {}
    sectors: list = d.get("sectors") or []
    links: list = d.get("links") or []

    # ── 1. 逐板块算目标名 ──
    mapping: dict[str, str] = {}       # 旧名 → 同花顺名
    drop: list[str] = []
    print(f"{'原板块':<16}{'票':>4}  {'→ 同花顺':<12}{'命中':>4}{'占比':>7}  判定")
    print("-" * 68)
    all_old = list(OrderedDict.fromkeys([s.get("name") for s in sectors] + list(stocks.keys())))
    for old in all_old:
        lst = stocks.get(old) or []
        codes = [p.get("code") for p in lst if p.get("code")]
        if is_ths_sector(old):                      # 已经是同花顺名
            mapping[old] = old
            print(f"{old:<16}{len(codes):>4}  {'(已是同花顺)':<12}{'':>4}{'':>7}  保留")
            continue
        if not codes:
            # 落盘里没带票 → 退一步用「申万成分股表」算（同一个人工口径，仍然是数据驱动）
            codes = _const_codes(old)
            if codes:
                tgt, hit, ratio = normalize_by_codes(codes)
                if tgt:
                    mapping[old] = tgt
                    print(f"{old:<16}{len(codes):>4}  {tgt:<12}{hit:>4}{ratio*100:>6.0f}%  映射(用成分股表)")
                    continue
                drop.append(old)
                print(f"{old:<16}{len(codes):>4}  {'——':<12}{hit:>4}{ratio*100:>6.0f}%  重合不足 → 丢弃")
                continue
            drop.append(old)
            print(f"{old:<16}{0:>4}  {'——':<12}{'':>4}{'':>7}  无成分股 → 丢弃")
            continue
        tgt, hit, ratio = normalize_by_codes(codes)
        if tgt:
            mapping[old] = tgt
            print(f"{old:<16}{len(codes):>4}  {tgt:<12}{hit:>4}{ratio*100:>6.0f}%  映射")
        else:
            drop.append(old)
            print(f"{old:<16}{len(codes):>4}  {'——':<12}{hit:>4}{ratio*100:>6.0f}%  重合不足 → 丢弃")

    # ── 2. 合并同花顺名相同的板块 ──
    merged_stocks: "OrderedDict[str, list]" = OrderedDict()
    for old, tgt in mapping.items():
        bucket = merged_stocks.setdefault(tgt, [])
        for p in (stocks.get(old) or []):
            if p.get("code") and all(x.get("code") != p.get("code") for x in bucket):
                bucket.append(p)
    for tgt in mapping.values():
        merged_stocks.setdefault(tgt, [])

    # ── 3. 重建 sectors（保持原出现顺序、按合并重算计数）──
    #    合并后同一 (消息, 板块) 可能重复（原两个申万板块并成同一个同花顺行业）→ 去重
    new_links = []
    _seen_link: set[tuple] = set()
    for l in links:
        old = l.get("sector")
        tgt = mapping.get(old)
        if not tgt:
            continue                                  # 丢弃无法映射板块的 link
        key = (l.get("msg"), tgt)
        if key in _seen_link:
            continue
        _seen_link.add(key)
        l = dict(l)
        l["sector"] = tgt
        new_links.append(l)

    msg_cnt: dict[str, int] = {}
    for l in new_links:
        msg_cnt[l["sector"]] = msg_cnt.get(l["sector"], 0) + 1

    new_sectors = []
    seen = set()
    for s in sectors:                                  # 先按原有顺序
        tgt = mapping.get(s.get("name"))
        if not tgt or tgt in seen:
            continue
        seen.add(tgt)
        new_sectors.append({
            "name": tgt, "sw1": tgt, "sw1_display": tgt,
            "msg_count": msg_cnt.get(tgt, 0),
            "stock_count": len(merged_stocks.get(tgt, [])),
            "pricing": s.get("pricing") or "",
            "reason": (s.get("reason") or "")[:160],
        })
    for tgt in merged_stocks:                          # 只在 stocks 里出现的补上
        if tgt in seen:
            continue
        seen.add(tgt)
        new_sectors.append({
            "name": tgt, "sw1": tgt, "sw1_display": tgt,
            "msg_count": msg_cnt.get(tgt, 0),
            "stock_count": len(merged_stocks.get(tgt, [])),
            "pricing": "", "reason": "",
        })

    bad = [s["name"] for s in new_sectors if not is_ths_sector(s["name"])]
    out = {
        "date": d.get("date"), "updated_at": d.get("updated_at"),
        "source": d.get("source"),
        "messages": d.get("messages") or [],
        "links": new_links,
        "sectors": new_sectors,
        "stocks": {k: v for k, v in merged_stocks.items()},
        "ths_fixed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    print()
    print(f"板块 {len(sectors)} → {len(new_sectors)}｜links {len(links)} → {len(new_links)}"
          f"｜丢弃板块 {len(drop)} 个")
    print(f"合并后: " + "、".join(f"{k}({len(v)}只)" for k, v in merged_stocks.items()))
    if drop:
        print(f"丢弃: {'、'.join(drop)}")
    print(f"非同花顺残留: {bad or '无 ✅'}")

    if dry:
        print("\n（--dry-run：未写文件）")
        return 0
    if bad:
        print("\n✗ 仍有非同花顺名，拒绝写入")
        return 2

    bak = FILE.with_name(FILE.name + ".bak-申万转同花顺")
    shutil.copy2(FILE, bak)
    FILE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n✅ 已写入（备份 {bak.name}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
