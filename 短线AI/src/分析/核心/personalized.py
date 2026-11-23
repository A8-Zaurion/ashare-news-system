"""个性化AI — 加载交易画像，所有分析以此为基准。"""
from pathlib import Path
import yaml

_PROFILE = None


def get_profile() -> dict:
    global _PROFILE
    if _PROFILE is None:
        # 正确路径：src/配置/交易风格、止损止盈、偏好/trader_profile.yaml（parent×3 = src）
        path = Path(__file__).parent.parent.parent / "配置" / "交易风格、止损止盈、偏好" / "trader_profile.yaml"
        if path.exists():
            _PROFILE = yaml.safe_load(path.read_text(encoding="utf-8")).get("profile", {})
        else:
            _PROFILE = {}
    return _PROFILE


def get_thinking_framework() -> str:
    """加载AI思考框架。"""
    path = Path(__file__).parent.parent.parent / "配置" / "AI思考步骤和人格" / "ai_thinking.yaml"
    if not path.exists():
        return ""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    flow = data.get("thinking_flow", {})
    steps = []
    for key in sorted(flow.keys()):
        step = flow[key]
        steps.append(f"{step['name']}: {step['question']} ({'; '.join(step['rules'][:3])})")
    persona = data.get("persona", "")
    return f"【思考框架】{'; '.join(steps)}\n【AI人格】{persona}"


def get_expectation_context_for_stocks(stock_codes: list[str]) -> str:
    """为给定的股票列表获取预期差上下文，供AI分析使用。"""
    if not stock_codes:
        return ""
    try:
        from src.存储.database import get_sessionmaker
        from src.分析.质控.expectation_gap import get_estimates_for_stocks, build_expectation_context
        import asyncio

        sm = get_sessionmaker()

        async def _lookup():
            async with sm() as session:
                estimates_map = await get_estimates_for_stocks(session, stock_codes)
                parts = []
                for code in stock_codes:
                    ests = estimates_map.get(code, [])
                    if ests:
                        name = ests[0].stock_name if ests[0].stock_name else code
                        ctx = build_expectation_context(code, name, ests)
                        if ctx:
                            parts.append(ctx)
                return "\n\n".join(parts)

        # 如果已有事件循环，用create_task；否则用asyncio.run
        try:
            loop = asyncio.get_running_loop()
            # 用同步方式：创建新的session并阻塞等待
            import concurrent.futures
            import threading

            async def _do():
                async with sm() as session:
                    estimates_map = await get_estimates_for_stocks(session, stock_codes)
                    parts = []
                    for code in stock_codes:
                        ests = estimates_map.get(code, [])
                        if ests:
                            name = ests[0].stock_name if ests[0].stock_name else code
                            ctx = build_expectation_context(code, name, ests)
                            if ctx:
                                parts.append(ctx)
                    return "\n\n".join(parts)

            # 在新线程的事件循环中运行
            result = [""]

            def _run():
                loop2 = asyncio.new_event_loop()
                asyncio.set_event_loop(loop2)
                try:
                    result[0] = loop2.run_until_complete(_do())
                finally:
                    loop2.close()

            t = threading.Thread(target=_run)
            t.start()
            t.join(timeout=10)
            return result[0]
        except RuntimeError:
            return asyncio.run(_lookup())

    except Exception:
        return ""


def _get_performance_summary() -> str:
    """从历史战绩生成摘要+市场环境+连败预警，喂给AI。"""
    try:
        import json
        perf_path = Path(__file__).parent.parent.parent / "配置" / "自动生成的历史战绩（只读）" / "performance.json"
        if not perf_path.exists():
            return ""
        data = json.loads(perf_path.read_text(encoding="utf-8")) or []
        settled = [r for r in data if r.get("result") is not None]
        if len(settled) < 3:
            return ""
        wins = sum(1 for r in settled if r["result"] == "win")
        rate = wins / len(settled) * 100

        # 按时段
        windows = {}
        for r in settled:
            w = r.get("tier", "未知")
            if w not in windows:
                windows[w] = {"t": 0, "w": 0}
            windows[w]["t"] += 1
            if r["result"] == "win":
                windows[w]["w"] += 1
        best_win = max(windows, key=lambda k: windows[k]["w"] / max(windows[k]["t"], 1)) if windows else "?"
        worst_win = min(windows, key=lambda k: windows[k]["w"] / max(windows[k]["t"], 1)) if windows else "?"

        # 最近5笔：判断当前状态
        recent = settled[-5:]
        recent_wins = sum(1 for r in recent if r["result"] == "win")
        streak_msg = ""
        if recent_wins <= 1 and len(recent) >= 3:
            streak_msg = f"⚠️ 最近5推仅赢{recent_wins}次，当前信号偏弱，建议更保守（缩小仓位、提高确认门槛）。"
        elif recent_wins >= 4:
            streak_msg = f"🔥 最近5推赢{recent_wins}次，当前信号偏强，可适度积极。"

        # 按代码统计（同股多次推荐的胜率）
        stock_stats = {}
        for r in settled:
            code = r.get("code", "")
            if code not in stock_stats:
                stock_stats[code] = {"t": 0, "w": 0}
            stock_stats[code]["t"] += 1
            if r["result"] == "win":
                stock_stats[code]["w"] += 1
        best_stock = max(stock_stats, key=lambda k: stock_stats[k]["w"] / max(stock_stats[k]["t"], 1))
        best_stock_rate = stock_stats[best_stock]["w"] / stock_stats[best_stock]["t"] * 100

        return (
            f"【历史战绩】总{len(settled)}推，胜率{rate:.0f}%。"
            f"最佳时段{best_win}，最差{worst_win}。"
            f"最佳个股{best_stock}({stock_stats[best_stock]['w']}/{stock_stats[best_stock]['t']}={best_stock_rate:.0f}%)。"
            f"{streak_msg}"
        )
    except Exception:
        return ""


def _get_market_regime() -> str:
    """检测当前市场环境（偏多/偏空/震荡），影响AI激进程度。使用同步HTTP避免事件循环冲突。"""
    try:
        import urllib.request, json
        req = urllib.request.Request(
            "https://push2.eastmoney.com/api/qt/stock/get?secid=1.000001&fields=f43,f170,f58",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.eastmoney.com/"},
        )
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read().decode("utf-8"))
        d = data.get("data", {})
        pct = (d.get("f170", 0) or 0) / 100
        if pct > 1:
            return f"📈 市场偏强（上证+{pct:.1f}%），AI可适度积极"
        elif pct < -1:
            return f"📉 市场偏弱（上证{pct:.1f}%），AI应更保守、提高选股门槛"
        else:
            return f"➡️ 市场震荡（上证{pct:+.1f}%），AI保持正常节奏"
    except Exception:
        return ""


def get_market_env() -> dict:
    """取上证指数的【当前涨跌】与【开盘缺口】，供看板/推送做环境预警。

    v2.7.98：数据依据（89 个交易日实测，2026-09-17）——
      · 昨日涨跌 → 今日涨跌 r=-0.114（**无法提前预判**，故 9:00 不能据此停推）
      · **开盘缺口 → 当日涨跌 r=+0.572**（低开>0.3% 的日子，当日收跌概率 **74%**）
    所以"大盘择时"只能做成【开盘后预警】，不能做成"推送前停推"。
    9:25 前无开盘价，缺口为 None（此时只显示实时涨跌）。
    """
    out = {"pct": None, "gap": None, "level": "unknown", "text": ""}
    pct = gap = None
    try:
        import urllib.request, json, re
        # ── 源1：新浪实时（2026-09-17 实测东财 push2 全线不可用，新浪正常）──
        # var hq_str_sh000001="名称,今开,昨收,当前价,最高,最低,..."
        req = urllib.request.Request(
            "https://hq.sinajs.cn/list=sh000001",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
        )
        txt = urllib.request.urlopen(req, timeout=5).read().decode("gbk", "ignore")
        m = re.search(r'"([^"]+)"', txt)
        if m:
            p = m.group(1).split(",")
            op, prev, cur = float(p[1]), float(p[2]), float(p[3])
            if prev > 0:
                pct = round((cur - prev) / prev * 100, 2)
                # v2.9.8：盘前（9:25 前未开盘）新浪返回【今开=0】，
                # 直接算 (0-昨收)/昨收 = −100% → 看板显示"⚠️ 大盘低开 −100%，建议观望"的假警报
                # （2026-09-21 早上实际出现）。今开<=0 视为"还没有开盘价"，缺口留空。
                if op > 0:
                    gap = round((op - prev) / prev * 100, 2)
        if pct is None:
            raise ValueError("sina empty")
    except Exception:
        # ── 源2：东财（备用）──
        try:
            import urllib.request, json
            req = urllib.request.Request(
                "https://push2.eastmoney.com/api/qt/stock/get"
                "?secid=1.000001&fields=f43,f170,f58,f17,f60",
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.eastmoney.com/"},
            )
            d = (json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8")).get("data") or {})
            cur = (d.get("f43") or 0) / 100
            _p = (d.get("f170") or 0) / 100
            op = (d.get("f17") or 0) / 100
            prev = (d.get("f60") or 0) / 100
            if prev > 0 and cur > 0:
                pct = round(_p, 2)
                gap = round((op - prev) / prev * 100, 2)
        except Exception:
            pass

    if pct is not None:
        out["pct"] = pct
        out["gap"] = gap
        if gap is not None and gap <= -0.3:
            out["level"] = "warn"
            out["text"] = f"⚠️ 大盘低开 {gap:+.2f}%（历史低开>0.3%时当日收跌概率74%），建议观望/轻仓"
        elif gap is not None and gap >= 0.3:
            out["level"] = "good"
            out["text"] = f"🟢 大盘高开 {gap:+.2f}%，环境偏强"
        elif pct <= -0.8:
            out["level"] = "warn"
            out["text"] = f"⚠️ 大盘走弱 {pct:+.2f}%，控制仓位"
        else:
            out["level"] = "normal"
            out["text"] = f"➡️ 大盘 {pct:+.2f}%，环境平稳"
    return out


def get_personalized_prefix() -> str:
    """生成个性化系统提示前缀（含画像+思考框架+历史战绩）。"""
    p = get_profile()
    framework = get_thinking_framework()
    perf = _get_performance_summary()
    if not p:
        return f"{framework}\n{perf}".strip()

    return (
        f"{framework}\n"
        f"【用户画像】消息面短线选手，保守风格，{p.get('capital','')}。"
        f"买入窗口：{','.join(p.get('buy_window',[]))}。"
        f"仓位：每笔{p.get('position','1-2成')}。"
        f"止损：{p.get('stop_loss','')}，止盈：{p.get('take_profit','')}。"
        f"持有：{p.get('hold_days','')}，周五{p.get('friday_rule','')}。"
        f"不买：{','.join(p.get('exclude',[]))}。"
        f"优先：{','.join(p.get('prefer',[]))}。"
        f"{perf}"
        f"\n{_get_market_regime()}"
        f"\n{_get_pattern_summary()}"
    )


def _get_pattern_summary() -> str:
    from src.分析.质控.pattern_matcher import get_personalized_patterns
    return get_personalized_patterns()
