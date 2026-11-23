# -*- coding: utf-8 -*-
"""查 AI 花费 —— 按天/按环节统计 DeepSeek 用量并估算金额。

用法：
    python 工具/查AI花费.py            # 今天 + 最近 7 天
    python 工具/查AI花费.py 2026-10-21  # 指定某天
    python 工具/查AI花费.py --days 30   # 最近 30 天

数据源：日志/llm_tokens.jsonl（每次 LLM 调用一行，含 prompt/completion tokens）
价格：deepseek-chat 输入 2 元/百万 tokens、输出 8 元/百万（缓存命中更便宜，这里按未命中保守估）
"""
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "日志" / "llm_tokens.jsonl"

# deepseek-chat 官方价（元/百万 tokens）；reasoner 更贵，但看板链路不用它
PRICE_IN = 2.0
PRICE_OUT = 8.0

# 环节名简化（去掉 src.分析.核心. 前缀）
def short(tag: str) -> str:
    if not tag:
        return "?"
    return tag.split(".")[-1]


def load_rows() -> list[dict]:
    if not LOG.exists():
        print(f"❌ 找不到 {LOG}")
        return []
    rows = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def summarize(rows: list[dict], day: str) -> tuple[int, int, int, float, dict]:
    """返回 (次数, 输入tokens, 输出tokens, 估算金额, 分环节明细)"""
    sel = [r for r in rows if str(r.get("ts", "")).startswith(day)]
    by_tag = defaultdict(lambda: [0, 0, 0])
    for r in sel:
        a = by_tag[short(r.get("tag", ""))]
        a[0] += 1
        a[1] += int(r.get("prompt_tokens") or 0)
        a[2] += int(r.get("completion_tokens") or 0)
    pin = sum(v[1] for v in by_tag.values())
    pout = sum(v[2] for v in by_tag.values())
    cost = pin / 1e6 * PRICE_IN + pout / 1e6 * PRICE_OUT
    return len(sel), pin, pout, cost, by_tag


def print_day(rows: list[dict], day: str) -> None:
    n, pin, pout, cost, by_tag = summarize(rows, day)
    print(f"\n【{day}】  共 {n} 次调用 ｜ 输入 {pin:,} ｜ 输出 {pout:,} ｜ 约 ¥{cost:.2f}")
    if not by_tag:
        print("  （当天无调用）")
        return
    print(f"  {'环节':28s}{'次数':>6s}{'输入tokens':>13s}{'输出tokens':>12s}{'金额':>9s}")
    for tag, (c, i, o) in sorted(by_tag.items(), key=lambda x: -x[1][1]):
        cc = i / 1e6 * PRICE_IN + o / 1e6 * PRICE_OUT
        print(f"  {tag:28s}{c:>6d}{i:>13,}{o:>12,}{('¥%.2f' % cc):>9s}")


def main() -> None:
    args = sys.argv[1:]
    rows = load_rows()
    if not rows:
        return

    if "--days" in args:
        try:
            k = int(args[args.index("--days") + 1])
        except Exception:
            k = 7
        days = [(date.today() - timedelta(days=i)).isoformat() for i in range(k - 1, -1, -1)]
        total = 0.0
        print(f"\n最近 {k} 天")
        print(f"  {'日期':12s}{'次数':>6s}{'输入tokens':>13s}{'金额':>9s}")
        for d in days:
            n, pin, pout, cost, _ = summarize(rows, d)
            if n == 0:
                continue
            total += cost
            print(f"  {d:12s}{n:>6d}{pin:>13,}{('¥%.2f' % cost):>9s}")
        print(f"\n  合计约 ¥{total:.2f} ｜ 日均 ¥{total / max(1, k):.2f}")
        return

    if args and args[0].isdigit() or (args and "-" in args[0]):
        print_day(rows, args[0])
        return

    today = date.today().isoformat()
    print_day(rows, today)
    print("\n最近 7 天：")
    total = 0.0
    for i in range(6, -1, -1):
        d = (date.today() - timedelta(days=i)).isoformat()
        n, pin, pout, cost, _ = summarize(rows, d)
        if n:
            total += cost
            print(f"  {d}  {n:>4d} 次  输入 {pin:>10,}   约 ¥{cost:.2f}")
    print(f"\n  7 天合计约 ¥{total:.2f}，日均 ¥{total / 7:.2f}")
    print("\n提示：想看某天明细 → python 工具/查AI花费.py 2026-10-21")
    print("      想看更长周期 → python 工具/查AI花费.py --days 30")


if __name__ == "__main__":
    main()
