#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
胜率更新.py — 收盘后从 performance.json 提取结算数据，自动写入 胜率统计.xlsx
独立脚本，可手动运行或被 orchestrator 调用。

表格结构（用户定制 v4：2026-10-18 取消 SAB + 只要总胜率）：
  胜率矩阵: 日期 | 总胜率          ← 只两列，逐日一行，一个交易日不漏
    - 左总原话："只要总胜率，要记录"；S级/A级/B级 三列已整表废弃
      （旧分档表留底：胜率统计.xlsx.bak-取消SAB）。
    - 总胜率 = 当日全部已结算推荐（不分级）；颜色 ≥80%深红｜50-79%浅红｜30-49%浅绿｜<30%深绿。
    - 当天出票但还没结算（9:15~15:20 之间）→ 该行照样出，显示"N只待结算"，收盘后自动变胜率。
    - 表每次整表重建（幂等），不会因为日期行缺失导致某天看不到数据。
  明细: 结果|日期|代码|名称|今收vs昨收|时段|分级|板块
    - 分级列：有 tier 写"X级"，无 tier（取消 SAB 后）留空。

【铁律】明细只追加不纠正！
  - 明细sheet：只在末尾追加新行，已有行绝不修改
  - 胜率矩阵sheet：整表重建（口径变了，见 v4 说明），历史分档表另有 .bak 留底

胜率颜色：
  - ≥80% 深红 | 50-79% 浅红 | 30-49% 浅绿 | <30% 深绿
"""

import json
import os
import sys
from datetime import datetime
from collections import defaultdict

# ── Windows 控制台编码 ──
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ═══════════════════════════════════════════════════════════
# 路径（硬编码，不依赖脚本所在目录）
# ═══════════════════════════════════════════════════════════
PROJECT_ROOT = r"C:\Users\44924\Desktop\hello\短线AI"
PERF_PATH = os.path.join(PROJECT_ROOT, "src/配置", "自动生成的历史战绩（只读）", "performance.json")
XLSX_PATH = r"C:\Users\44924\Desktop\hello\胜率统计-AI\胜率统计.xlsx"

# ═══════════════════════════════════════════════════════════
# 窗口映射（performance.json entry_window → 明细「时段」列显示名）
# ═══════════════════════════════════════════════════════════
WINDOW_MAP = {
    # 早盘系列 → 早盘开盘
    "早盘": "早盘开盘", "早盘开盘": "早盘开盘",
    "竞价": "早盘开盘", "竞价扫描": "早盘开盘", "竞价确认": "早盘开盘",
    "开盘确认": "早盘开盘", "morning": "早盘开盘",
}

# ═══════════════════════════════════════════════════════════
# 矩阵口径（v4：整表只有 日期 + 总胜率，S/A/B 分列已删）
# ═══════════════════════════════════════════════════════════
# 历史记录里出现过的合法档位（取消 SAB 后不会再产生新值）；
# 只用来把历史脏档位（C 等）排除掉，保证既有历史数字不变。
VALID_TIERS = ("S", "A", "B")

# 结果映射
RESULT_MAP = {"win": "赢", "loss": "亏", "tie": "平", None: "待结算"}

# Excel日期基准（1899-12-30 = day 0，Excel兼容）
EXCEL_DATE_BASE = datetime(1899, 12, 30)


def safe_print(msg: str) -> None:
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode("ascii"))


def load_performance() -> list:
    if not os.path.exists(PERF_PATH):
        safe_print(f"[胜率更新] 未找到 performance.json: {PERF_PATH}")
        return []
    with open(PERF_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def load_existing_detail_codes(xlsx_path: str) -> set:
    """从明细sheet读取已有的 (code, date) 用于去重。"""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx_path)
    ws = wb["明细"]
    existing = set()
    for row in ws.iter_rows(min_row=3, max_row=ws.max_row, min_col=2, max_col=3, values_only=True):
        date_val, code_val = row
        if date_val and code_val:
            if isinstance(date_val, datetime):
                date_str = date_val.strftime("%Y-%m-%d")
            else:
                date_str = str(date_val).strip()
            code_str = str(code_val).strip()
            if code_str and len(code_str) >= 6:
                code_str = code_str[:6]
                existing.add((code_str, date_str))
    wb.close()
    return existing


def get_or_create_styles():
    """返回格式定义（4档颜色）。"""
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )
    header_font = Font(name="微软雅黑", size=11, bold=True)
    normal_font = Font(name="微软雅黑", size=11)
    title_font = Font(name="微软雅黑", size=14, bold=True)
    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")

    # 四档颜色
    deep_red = PatternFill(start_color="FFE57373", end_color="FFE57373", fill_type="solid")     # ≥80%
    light_red = PatternFill(start_color="FFFFC7CE", end_color="FFFFC7CE", fill_type="solid")    # 50-79%
    light_green = PatternFill(start_color="FFC6EFCE", end_color="FFC6EFCE", fill_type="solid")  # 30-49%
    deep_green = PatternFill(start_color="FF81C784", end_color="FF81C784", fill_type="solid")   # <30%

    return {
        "thin_border": thin_border,
        "header_font": header_font,
        "normal_font": normal_font,
        "title_font": title_font,
        "center_align": center_align,
        "left_align": left_align,
        "deep_red": deep_red,
        "light_red": light_red,
        "light_green": light_green,
        "deep_green": deep_green,
    }


def pick_fill(rate: float, styles: dict):
    """根据胜率返回对应颜色。≥80%深红 | 50-79%浅红 | 30-49%浅绿 | <30%深绿。"""
    if rate >= 0.80:
        return styles["deep_red"]
    elif rate >= 0.50:
        return styles["light_red"]
    elif rate >= 0.30:
        return styles["light_green"]
    else:
        return styles["deep_green"]


def map_window(entry_window: str) -> str:
    """将 performance.json 的 entry_window 映射为标准窗口名。"""
    if not entry_window:
        return "盘中实时"
    # 精确匹配
    if entry_window in WINDOW_MAP:
        return WINDOW_MAP[entry_window]
    # 模糊匹配
    for k, v in WINDOW_MAP.items():
        if k in entry_window:
            return v
    return "盘中实时"


def format_return_str(day1_return, price=None) -> str:
    """格式化收益字符串。"""
    if day1_return is not None:
        return f"{day1_return:+.1f}%"
    if price is not None and price > 0:
        return f"@ {price:.2f}"
    return "待结算"


# ═══════════════════════════════════════════════════════════
# 更新明细 sheet
# ═══════════════════════════════════════════════════════════
def update_detail_sheet(ws, new_records: list, styles: dict, start_row: int):
    """追加新记录到明细sheet，从 start_row 开始。"""
    for i, rec in enumerate(new_records):
        r = start_row + i
        result_cn = RESULT_MAP.get(rec.get("result"), "待结算")
        day1 = rec.get("day1_return")
        entry_price = rec.get("price")
        entry_window = rec.get("entry_window", "")
        window_simple = map_window(entry_window)
        tier = rec.get("tier", "") or ""

        # 结果列特殊处理：赢的显示图标，亏损待结算显示"待结算"
        cell_a = ws.cell(row=r, column=1, value=result_cn)

        date_str = rec.get("date", "")
        cell_b = ws.cell(row=r, column=2, value=date_str)

        cell_c = ws.cell(row=r, column=3, value=rec.get("code", ""))

        cell_d = ws.cell(row=r, column=4, value=rec.get("name", ""))

        ret_str = format_return_str(day1, entry_price)
        cell_e = ws.cell(row=r, column=5, value=ret_str)

        cell_f = ws.cell(row=r, column=6, value=window_simple)

        tier_str = (tier + "级") if tier else None   # 取消 SAB 后新记录无分级 → 留空
        cell_g = ws.cell(row=r, column=7, value=tier_str)

        cell_h = ws.cell(row=r, column=8, value=rec.get("source", ""))

        # 应用格式
        for cell in [cell_a, cell_b, cell_c, cell_d, cell_e, cell_f, cell_g, cell_h]:
            cell.font = styles["normal_font"]
            cell.border = styles["thin_border"]

        # 赢=红，亏=绿（注意：此处的逻辑是 ≥50%红应用于单元格背景）
        if result_cn == "赢":
            # 赢：高亮浅红（赢是好的）
            for cell in [cell_a, cell_b, cell_c, cell_d, cell_e, cell_f, cell_g, cell_h]:
                cell.fill = styles["light_red"]
        elif result_cn == "亏":
            for cell in [cell_a, cell_b, cell_c, cell_d, cell_e, cell_f, cell_g, cell_h]:
                cell.fill = styles["deep_green"]


# ═══════════════════════════════════════════════════════════
# 更新胜率矩阵 sheet
# ═══════════════════════════════════════════════════════════
def compute_day_stats(all_records: list) -> dict:
    """按日期汇总当日总胜率（不分级 —— 取消 SAB 后的唯一口径）。

    返回 {日期: {"total": n, "win": m}}，只含已结算记录。
    历史脏档位（C 等）沿用旧口径排除，保证既有历史数字不变。
    """
    day_total: dict = defaultdict(lambda: {"total": 0, "win": 0})
    for rec in all_records:
        d = str(rec.get("date") or "").strip()
        if not d or rec.get("result") is None:
            continue  # 只统计已结算的
        t = (rec.get("tier") or "").strip().upper()
        if t and t not in VALID_TIERS:
            continue  # 历史脏档位（C）不计入，保持历史一致
        day_total[d]["total"] += 1
        if rec.get("result") == "win":
            day_total[d]["win"] += 1
    return day_total


def compute_detail_only_stats(ws_detail, known_dates: set) -> dict:
    """用「明细」补齐 performance.json 里已经不存在的历史交易日。

    背景：performance.json 会裁剪老记录，明细是只追加不删的 → 个别老交易日
    （如 2026-08-05）只在明细里有。不补就会出现"这天明明有记录，矩阵里却没行"。
    """
    extra: dict = {}
    for row_idx in range(3, ws_detail.max_row + 1):
        dv = ws_detail.cell(row=row_idx, column=2).value
        rv = ws_detail.cell(row=row_idx, column=1).value
        if not dv or not rv:
            continue
        ds = dv.strftime("%Y-%m-%d") if hasattr(dv, "strftime") else str(dv).strip()
        if not ds or ds in known_dates:
            continue
        res = str(rv).strip()
        if res not in ("赢", "亏", "平"):
            continue  # 待结算不算
        s = extra.setdefault(ds, {"total": 0, "win": 0})
        s["total"] += 1
        if res == "赢":
            s["win"] += 1
    return extra


def compute_pending_counts(all_records: list) -> dict:
    """按日期统计「还没结算」的推荐数 → {日期: n}。

    当天出票后（9:15）到收盘结算（15:20）之间，胜率算不出来，
    但左总要求"每个交易日都要有记录"，所以这行照样出，只是显示"N只待结算"。
    """
    pend: dict = defaultdict(int)
    for rec in all_records:
        d = str(rec.get("date") or "").strip()
        if not d or rec.get("result") is not None:
            continue
        pend[d] += 1
    return dict(pend)


def rebuild_matrix_sheet(wb, all_records: list, styles: dict) -> int:
    """重建「胜率矩阵」= 日期 + 总胜率 两列（2026-10-18 左总"只要总胜率"）。

    取消 SAB 后 S级/A级/B级 三列已无意义 → 整表重建，逐日一行，一个交易日不漏。
    历史分档表留底在 胜率统计.xlsx.bak-取消SAB。
    返回写入的交易日数。
    """
    from openpyxl.styles import Font, Alignment

    day_total = compute_day_stats(all_records)

    # ── 明细里独有的老交易日也要有行（performance.json 会裁剪老记录）──
    if "明细" in wb.sheetnames:
        extra = compute_detail_only_stats(wb["明细"], set(day_total))
        if extra:
            safe_print(f"[胜率更新] 明细补回 {len(extra)} 个老交易日：{', '.join(sorted(extra))}")
            for ds, s in extra.items():
                day_total[ds] = s

    # ── 整表重建（旧表含 S/A/B 三列，已按左总要求废弃）──
    if "胜率矩阵" in wb.sheetnames:
        del wb["胜率矩阵"]
    ws = wb.create_sheet("胜率矩阵", 0)

    title_font = Font(name="华文楷体", size=14, bold=True)
    header_font = Font(name="华文楷体", size=16, bold=True)
    body_font = Font(name="华文楷体", size=11)
    center = Alignment(horizontal="center", vertical="center")

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    ws["A1"] = f"胜率统计 · 更新于 {now_str}"
    ws["A1"].font = title_font
    ws["A1"].alignment = center
    ws.merge_cells("A1:B1")

    for addr, text in (("A2", "日期"), ("B2", "总胜率")):
        cell = ws[addr]
        cell.value = text
        cell.font = header_font
        cell.alignment = center

    row = 3
    pending = compute_pending_counts(all_records)
    for ds in sorted(set(day_total) | set(pending)):
        try:
            d = datetime.strptime(ds, "%Y-%m-%d").date()
        except Exception:
            continue

        stats = day_total.get(ds, {"total": 0, "win": 0})
        if stats["total"] > 0:
            rate = stats["win"] / stats["total"]
            rate_text = f"{stats['win']}/{stats['total']}={rate*100:.0f}%"
        else:
            # 当天还没结算：照样出行，标明待结算，别让这天在表里消失
            rate = None
            rate_text = f"{pending.get(ds, 0)}只待结算"

        cell_date = ws.cell(row=row, column=1, value=d)
        cell_date.number_format = "yyyy-mm-dd"          # 左边时间必须能看出来
        cell_rate = ws.cell(row=row, column=2, value=rate_text)

        for cell in (cell_date, cell_rate):
            cell.font = body_font
            cell.border = styles["thin_border"]
            cell.alignment = center
        if rate is not None:
            cell_rate.fill = pick_fill(rate, styles)
        row += 1

    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 20
    ws.freeze_panes = "A3"
    return row - 3


# ═══════════════════════════════════════════════════════════
# 主函数
# ═══════════════════════════════════════════════════════════
def _cleanup(path: str) -> None:
    """保存失败时清掉临时文件，别留垃圾。"""
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def main():
    safe_print("[胜率更新] 开始...")

    records = load_performance()
    if not records:
        safe_print("[胜率更新] performance.json 为空，退出。")
        return

    settled = [r for r in records if r.get("result") is not None]
    pending = [r for r in records if r.get("result") is None]
    safe_print(f"[胜率更新] 已结算 {len(settled)} 条，待结算 {len(pending)} 条")

    import openpyxl

    # ── 去重：只追加新记录 ──
    existing = load_existing_detail_codes(XLSX_PATH)
    new_records = []
    for rec in records:
        code = str(rec.get("code", ""))[:6]
        date_str = rec.get("date", "")
        if (code, date_str) not in existing:
            new_records.append(rec)
            existing.add((code, date_str))

    if not new_records:
        safe_print("[胜率更新] 无新记录，仅刷新胜率矩阵。")

    # ── 打开xlsx ──
    try:
        wb = openpyxl.load_workbook(XLSX_PATH)
    except PermissionError:
        safe_print("[胜率更新] 打开失败: 胜率统计.xlsx 正被 Excel 占用，请关闭后重试！")
        return 1
    except Exception as e:
        safe_print(f"[胜率更新] 打开失败: {e}")
        return 1
    styles = get_or_create_styles()

    # ── 更新明细（追加模式）──
    ws_detail = wb["明细"]

    if new_records:
        # 找到真正的最后一行（跳过空行）
        insert_row = ws_detail.max_row + 1
        for row_idx in range(ws_detail.max_row, 2, -1):
            has_data = any(
                ws_detail.cell(row=row_idx, column=c).value is not None
                for c in range(1, 9)
            )
            if has_data:
                insert_row = row_idx + 1
                break

        update_detail_sheet(ws_detail, new_records, styles, insert_row)
        # 更新明细标题时间
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        ws_detail["A1"] = f"明细 · 更新于 {now_str}"
        safe_print(f"[胜率更新] 明细新增 {len(new_records)} 条记录。")

    # ── 重建胜率矩阵（日期 + 总胜率）──
    n_days = rebuild_matrix_sheet(wb, records, styles)
    safe_print(f"[胜率更新] 胜率矩阵已重建 {n_days} 个交易日（日期 + 总胜率）。")

    # ── 保存：先写临时文件再原子替换 ──
    # 2026-10-18：19:04 表被写坏成 6.4KB（zip 目录缺失），直接 wb.save 有写一半的风险，
    #            改为 save 到 .tmp → os.replace 原子覆盖。
    tmp_path = XLSX_PATH + ".tmp"
    try:
        wb.save(tmp_path)
        wb.close()
        os.replace(tmp_path, XLSX_PATH)
    except PermissionError:
        safe_print("[胜率更新] 保存失败: 胜率统计.xlsx 正被 Excel 占用，请关闭后重试！")
        _cleanup(tmp_path)
        return 1
    except Exception as e:
        safe_print(f"[胜率更新] 保存失败: {e}")
        _cleanup(tmp_path)
        return 1

    # ── 落盘后自检：能重新打开才算成功 ──
    try:
        _chk = openpyxl.load_workbook(XLSX_PATH)
        _ok = "胜率矩阵" in _chk.sheetnames and "明细" in _chk.sheetnames
        _chk.close()
        if not _ok:
            safe_print("[胜率更新] ⚠️ 保存后自检失败：sheet 缺失！")
            return 1
    except Exception as e:
        safe_print(f"[胜率更新] ⚠️ 保存后自检失败（文件可能损坏）: {type(e).__name__}: {e}")
        return 1

    safe_print(f"[胜率更新] 完成! 已保存: {XLSX_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
