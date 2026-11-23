"""CMD 控制台美化输出。"""
import os
import sys
from datetime import datetime, timezone, timedelta

BEIJING_TZ = timezone(timedelta(hours=8))


def clear():
    """清屏（无控制台时静默失败，v2.7.24 防 Errno 22 刷屏）。"""
    try:
        os.system("cls" if os.name == "nt" else "clear")
    except Exception:
        pass


def banner():
    """顶部标题栏。"""
    now = datetime.now(BEIJING_TZ).strftime("%H:%M:%S")
    print("=" * 60)
    print(f"  A股短线监控  |  {now}  |  按 Ctrl+C 退出")
    print("=" * 60)


def print_item(item, index=None):
    """打印一条消息，根据重要性自动格式化。"""
    source = item.source_id
    title = item.title
    imp = item.importance
    tags = item.tags

    # 选择图标
    if "涨停" in title or "up" in title.lower():
        icon, color = "🔴", "RED"
    elif "跌停" in title or "down" in title.lower():
        icon, color = "🟢", "GREEN"
    elif imp >= 7:
        icon, color = "⚡", "YELLOW"
    elif "index" in str(tags):
        icon, color = "📊", "BLUE"
    else:
        icon, color = "  ", ""

    # 来源
    src_map = {"sina": "新浪财经", "cls": "财联社", "jin10": "金十"}
    src_name = src_map.get(source, source)

    # 时间
    now = datetime.now(BEIJING_TZ).strftime("%H:%M:%S")

    # 序号
    num = f"#{index}" if index else ""

    # 格式化输出
    line = f"{icon} [{now}] {title[:65]}"
    print(line)


def dashboard(stats, latest_items, batch_title=""):
    """打印看板。

    stats: {"total": int, "by_source": dict}
    latest_items: list of NewsItem
    v2.7.24: 服务后台启动无有效控制台句柄时 os.system("cls")/print 抛 Errno 22 → 整体降级静默，
    不再每轮抓取都刷错误日志（CMD看板仅辅助显示，失败不影响任何功能）。
    """
    try:
        clear()
        banner()

        # 统计行
        total = stats.get("total", 0)
        sources = stats.get("by_source", {})
        src_str = " | ".join(f"{k}:{v}" for k, v in sources.items())
        print(f"  累计入库: {total} 条  |  {src_str}")
        print("-" * 60)

        if batch_title:
            print(f"  【{batch_title}】")

        # 最新消息
        for i, item in enumerate(latest_items[:15], 1):
            print_item(item, i)

        print("-" * 60)
        sys.stdout.flush()
    except Exception:
        pass  # 无控制台/句柄失效：静默降级（v2.7.24）
