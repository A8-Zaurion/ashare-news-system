#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
复盘更新.py — 交易日收盘后自动运行。
从 performance.json 提取 loss 记录，调用AI分析错误原因，写入每日复盘文件。

规则（v2.7.56 起：每日一个文件；v2.7.84 起回溯3天）：
  - 处理【最近3个自然日】的 loss 记录（含今天）——当天复盘没跑成时，
    隔天/周末开机还能补上；只回溯3天，不把手动删除的历史归档补回来
  - 文件：复盘统计-AI\\复盘-YYYY-MM-DD.txt（用户手动删文件即删该天复盘）
  - 同代码去重（当天文件内同日同股只分析一次；文件已存在只追加新股票）
  - AI自动做六问反查，输出：错误类型 + 根因 + 教训 + 详细剖析
  - 被 orchestrator 在15:05自动调用（stdout 输出 📌 摘要行供微信推送）
"""

import json
import os
import sys
import asyncio
from datetime import datetime, date, timedelta
from collections import defaultdict

# ── Windows 控制台编码 ──
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ═══════════════════════════════════════════════════════════
# 路径
# ═══════════════════════════════════════════════════════════
PROJECT_ROOT = r"C:\Users\44924\Desktop\hello\短线AI"
PERF_PATH = os.path.join(PROJECT_ROOT, "src/配置", "自动生成的历史战绩（只读）", "performance.json")
REVIEW_DIR = r"C:\Users\44924\Desktop\hello\复盘统计-AI"

# 引入项目LLM客户端
sys.path.insert(0, PROJECT_ROOT)

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def safe_print(msg: str) -> None:
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode("ascii"))


def load_performance() -> list:
    if not os.path.exists(PERF_PATH):
        safe_print(f"[复盘更新] 未找到 performance.json: {PERF_PATH}")
        return []
    with open(PERF_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def review_path_for(d: date) -> str:
    """每日复盘文件路径：复盘-YYYY-MM-DD.txt（v2.7.56）"""
    return os.path.join(REVIEW_DIR, f"复盘-{d.isoformat()}.txt")


def load_day_review(d: date) -> str:
    """读当天复盘文件；不存在返回空串（由写入时带头创建）。"""
    path = review_path_for(d)
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def extract_existing_codes(text: str) -> set:
    """从复盘文本中提取已有股票代码，用于去重。"""
    existing = set()
    for line in text.splitlines():
        if line.strip().startswith("【") and "】" in line:
            # 格式: 【605499 东鹏饮料】
            inner = line.strip().split("【")[1].split("】")[0]
            code = inner.split()[0] if inner else ""
            if code.isdigit() and len(code) == 6:
                existing.add(code)
    return existing


def get_date_header(d: date) -> str:
    return f"{d.year}年{d.month}月{d.day}日（{WEEKDAY_CN[d.weekday()]}）"


def format_summary_line(ai: dict, code: str, name: str) -> str:
    """单行推送摘要（v2.7.14：供 orchestrator 提取进微信全天复盘推送）。"""
    return (f"📌 {code} {name} | 错误类型:{ai.get('错误类型', '未知')} "
            f"| 根因:{ai.get('根因', '待分析')} | 教训:{ai.get('教训', '继续观察')}")


def format_single_stock(ai: dict, windows: list) -> str:
    """格式化单只股票的AI分析结果（v2.7.41 详细版）。

    比旧版多展示：当时选股逻辑/消息面催化剂/六问断裂点/盘面表现/后续建议。
    """
    code = ai.get("code", "?")
    name = ai.get("name", "?")
    industry = ai.get("行业", "")

    # 窗口信息
    win_lines = []
    for w in windows:
        price = w.get("price", 0) or 0
        ret = w.get("day1_return", 0) or 0
        tier = w.get("tier", "?")
        ew = w.get("entry_window", "?")
        p_str = f"@{price:.2f}" if price > 0 else ""
        win_lines.append(f"{ew}{tier}级{p_str}→{ret:+.1f}%")

    parts = [
        "",
        f"【{code} {name}】{(' ' + industry) if industry else ''}",
        f"  {' | '.join(win_lines)}",
    ]
    # 详细字段（v2.7.41 新增）
    _detail_fields = [
        ("当时选股逻辑", "当时逻辑"),
        ("消息面催化剂", "催化剂"),
        ("六问断裂点", "六问断裂"),
        ("盘面表现", "盘面"),
        ("错误类型", "错误类型"),
        ("根因", "根因"),
        ("教训", "教训"),
        ("后续建议", "后续建议"),
    ]
    for key, label in _detail_fields:
        val = ai.get(key)
        if val:
            parts.append(f"  {label}: {val}")
    # 兜底：确保至少显示错误类型/根因/教训
    if not any(ai.get(k) for k, _ in _detail_fields[4:]):
        parts.append(f"  错误类型: {ai.get('错误类型', '待分析')}")
        parts.append(f"  根因: {ai.get('根因', 'AI未返回结果')}")
        parts.append(f"  教训: {ai.get('教训', '手动补充')}")
    parts.append("")
    return "\n".join(parts)


async def _ai_analyze_one(code: str, entries: list, persona: str) -> dict:
    """单只亏损股单独调一次 AI，输出详细剖析。

    v2.7.41 改造：从"全部亏损股塞一次调用"改为"每只单独调用"——
    根治 8/31 复盘全部"AI未返回结果"的超限故障（34只挤一个调用、
    max_tokens=800 输出被截断 → JSON解析失败 → 全部失败）。
    每只单独调用：JSON 不截断、失败只影响单只。
    """
    from src.分析.核心.llm_client import llm_client

    name = entries[0].get("name", code)
    # 合并同股不同窗口
    windows_info = []
    for e in entries:
        price = e.get("price", 0) or 0
        ret = e.get("day1_return", 0) or 0
        tier = e.get("tier", "?")
        ew = e.get("entry_window", "?")
        p_str = f"@{price:.2f}" if price > 0 else ""
        windows_info.append(f"{ew}{tier}级{p_str} 收益{ret:+.1f}%")
    ctx = f"{code} {name} | {' / '.join(windows_info)}"

    try:
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是短线失败分析师。针对这只今天亏损的股票，做一份复盘剖析，用单点穿透六问反查逻辑断裂点。\n"
                "输出JSON：{\"code\":\"\",\"name\":\"\",\"行业\":\"一句话\",\n"
                "\"当时选股逻辑\":\"为什么当时会推荐它（基于什么消息/逻辑）\",\n"
                "\"消息面催化剂\":\"当时的利好催化剂是什么\",\n"
                "\"六问断裂点\":\"单点穿透六问中哪一环出了问题（改了啥/幅度/谁受益/周期/定价/漏洞）\",\n"
                "\"盘面表现\":\"当日走势特征，是否利好出尽/高开低走/逆势下跌等\",\n"
                "\"错误类型\":\"选股/时机/消息判断/市场环境\",\n"
                "\"根因\":\"一句话说明为什么推荐逻辑没兑现\",\n"
                "\"教训\":\"一句话规则，下次遇到这种情况怎么做\",\n"
                "\"后续建议\":\"如果后续还关注，该怎么处理\"}\n"
                "要求：每个字段都要具体、专业、避免空话，各1-2句话。"
            ),
            user_prompt=f"今天亏损的股票：\n{ctx}",
            max_tokens=900,
            temperature=0.3,
        )
        if isinstance(result, dict) and result:
            result["code"] = code
            result["name"] = name
            return result
    except Exception as e:
        safe_print(f"[复盘更新] 单只AI分析失败 {code}: {e}")

    return {"code": code, "name": name, "错误类型": "待分析", "根因": "AI未返回结果", "教训": "手动补充"}


async def _ai_summarize_day(pending_entries: list, ai_results: dict) -> str:
    """当天整体 AI 总结：最成功选股 + 最典型失败模式 + 明天建议。

    一次调用，覆盖当天全部亏损股分析结果。
    """
    from src.分析.核心.llm_client import llm_client
    from src.分析.核心.personalized import get_personalized_prefix
    from src.配置.settings import settings

    if not settings.LLM_API_KEY or not ai_results:
        return ""
    try:
        persona = get_personalized_prefix()
        # 汇总每只的分析摘要供AI做整体判断
        lines = []
        for code, ai in ai_results.items():
            name = ai.get("name", code)
            err = ai.get("错误类型", "未知")
            root = ai.get("根因", "")
            lesson = ai.get("教训", "")
            lines.append(f"- {code} {name} | 错误类型:{err} | 根因:{root} | 教训:{lesson}")
        ctx = "\n".join(lines)
        result = await llm_client.chat_json(
            system_prompt=(
                f"{persona}\n"
                "你是短线交易复盘官。基于今天全部亏损股的分析，做整体复盘总结。\n"
                "输出JSON：{\"最成功选股\":\"今天推得对/胜率高的是哪个方向或哪类，为什么\",\n"
                "\"典型失败模式\":\"今天亏损股最集中的共同问题（如追高/逆势/消息兑现）\",\n"
                "\"明天建议\":[\"具体建议1\",\"具体建议2\",\"具体建议3\"]}\n"
                "要求：具体、可执行，避免空话。"
            ),
            user_prompt=f"今天亏损股分析汇总：\n{ctx}",
            max_tokens=600,
            temperature=0.3,
        )
        if isinstance(result, dict) and result:
            lines2 = ["", "### 📋 当日整体复盘总结", ""]
            if result.get("最成功选股"):
                lines2.append(f"**✅ 今日亮点**: {result['最成功选股']}")
            if result.get("典型失败模式"):
                lines2.append(f"**⚠️ 典型失败模式**: {result['典型失败模式']}")
            for adv in (result.get("明天建议") or [])[:3]:
                lines2.append(f"  💡 {adv}")
            return "\n".join(lines2)
    except Exception as e:
        safe_print(f"[复盘更新] 当日AI总结失败: {e}")
    return ""


async def ai_analyze_losses(losses_by_code: dict) -> dict:
    """逐只调用AI分析亏损股票（v2.7.41）。每只单独调用，带小并发加速。

    返回 {code: ai_detail_dict}
    """
    from src.分析.核心.personalized import get_personalized_prefix
    from src.配置.settings import settings

    if not settings.LLM_API_KEY:
        safe_print("[复盘更新] LLM API Key未配置，跳过AI分析")
        return {}

    persona = get_personalized_prefix()
    items = list(losses_by_code.items())
    results: dict = {}
    # 小并发加速：同时跑 CONCURRENT 只，避免几十只串行太慢
    CONCURRENT = 5
    import asyncio as _aio

    sem = _aio.Semaphore(CONCURRENT)

    async def worker(code, entries):
        async with sem:
            return await _ai_analyze_one(code, entries, persona)

    tasks = [worker(code, entries) for code, entries in items]
    done = await _aio.gather(*tasks)
    for r in done:
        if r and r.get("code"):
            results[r["code"]] = r
    safe_print(f"[复盘更新] AI分析完成 {len(results)}/{len(items)} 只")
    return results


def append_day_review(d: date, day_entries: list, ai_results: dict, day_summary: str = "") -> list:
    """写入当天复盘文件（v2.7.56：每日一个文件）。

    行为：
      - 当天文件不存在 → 带头新建（日期标题 + 分隔线）
      - 当天文件已存在 → 只追加当天还没写入的股票（按 code 去重）
      - 当日整体总结只在当天文件里出现一次（已存在则不重复加）

    返回本次写入股票的 📌 推送摘要行列表。
    """
    if not day_entries:
        return []

    text = load_day_review(d)
    date_header = get_date_header(d)

    # 去重代码（只跟当天文件比，历史缺失不补——用户手动删文件即删该天）
    existing_codes = extract_existing_codes(text)
    new_by_code = defaultdict(list)
    for e in day_entries:
        code = e["code"]
        if code not in existing_codes:
            new_by_code[code].append(e)

    if not new_by_code:
        safe_print(f"[复盘更新] {date_header} 无新loss记录")
        return []

    safe_print(f"[复盘更新] {date_header} 新增 {len(new_by_code)} 只亏损股")

    # 文件不存在 → 带头
    head = ""
    if not text.strip():
        sep = "=" * 40
        head = f"{date_header} 复盘\n{sep}\n\n"

    # 组装本次新内容
    body_lines = []
    summaries = []
    for code, entries in new_by_code.items():
        ai = ai_results.get(code, {})
        if not ai:
            ai = {"code": code, "name": entries[0].get("name", code),
                  "错误类型": "待分析", "根因": "AI未返回结果", "教训": "手动补充"}
        summaries.append(format_summary_line(ai, code, entries[0].get("name", code)))
        body_lines.append(format_single_stock(ai, entries))

    # 当日整体总结：只在当天文件里出现一次
    if day_summary and "当日整体复盘总结" not in text:
        body_lines.append(day_summary)

    # 拼装：头 + 已有内容（去尾空行）+ 新内容
    text_body = text.rstrip("\n")
    if text_body:
        text_body += "\n\n"
    full = head + text_body + "\n".join(body_lines) + "\n"

    os.makedirs(REVIEW_DIR, exist_ok=True)
    with open(review_path_for(d), "w", encoding="utf-8") as f:
        f.write(full)

    return summaries


async def main_async():
    safe_print("[复盘更新] 开始...")

    records = load_performance()
    if not records:
        safe_print("[复盘更新] performance.json 为空，退出。")
        return

    # v2.7.84：处理【最近3个自然日】的 loss（不再只处理当天）——
    # 电脑休眠/没开机导致当天复盘没跑成时，隔天或周末开机还能补上；
    # 只回溯3天，避免把用户手动删除的历史归档文件重新补回来。
    today = date.today()
    lookback = {(today - timedelta(days=i)).isoformat() for i in range(3)}
    target_losses = [
        r for r in records
        if r.get("result") == "loss" and r.get("date") in lookback
    ]
    if not target_losses:
        safe_print("[复盘更新] 近3日无亏损 ✅")
        return

    safe_print(f"[复盘更新] 近3日 {len(target_losses)} 条 loss 记录")

    # 按日期分组（旧→新），逐日执行：读文件去重 → AI分析 → 写当日文件
    by_date = defaultdict(list)
    for r in target_losses:
        by_date[r.get("date")].append(r)

    all_summaries = []
    for d_str in sorted(by_date.keys()):
        d = date.fromisoformat(d_str)
        day_losses = by_date[d_str]

        # 读当日文件去重（同日重跑只补新股票）
        text = load_day_review(d)
        existing_codes = extract_existing_codes(text)
        pending = [r for r in day_losses if r["code"] not in existing_codes]
        if not pending:
            safe_print(f"[复盘更新] {d_str} {len(day_losses)} 只亏损股已复盘，跳过。")
            continue
        safe_print(f"[复盘更新] {d_str} 待写入 {len(pending)} 只亏损股（去重后）")

        # 待写 loss 明细（按代码分组，供 AI 分析）
        losses_by_code = defaultdict(list)
        for r in pending:
            losses_by_code[r["code"]].append(r)

        # AI分析
        safe_print(f"[复盘更新] 调用AI分析 {d_str} 的 {len(losses_by_code)} 只亏损股...")
        ai_results = await ai_analyze_losses(dict(losses_by_code))

        # v2.7.41：当日整体复盘总结（一次AI调用）
        day_summary = await _ai_summarize_day(list(losses_by_code.values()), ai_results)
        if day_summary:
            safe_print(f"[复盘更新] {d_str} 当日整体复盘总结已生成")

        # 写入当日复盘文件（v2.7.56：复盘-YYYY-MM-DD.txt）
        summaries = append_day_review(d, pending, ai_results, day_summary)
        if summaries:
            all_summaries.extend(summaries)
            safe_print(f"[复盘更新] 完成! 已保存: {review_path_for(d)}")

    if not all_summaries:
        safe_print("[复盘更新] 无新loss记录，退出。")
        return

    # v2.7.14：把每只亏损股的AI分析摘要输出到 stdout，orchestrator 提取进微信推送
    for s in all_summaries:
        safe_print(s)


def main():
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
